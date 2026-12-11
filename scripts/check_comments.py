#!/usr/bin/env python3
"""Parse owned engineering sources and reject ordinary comments."""
from __future__ import annotations

import argparse
import ast
from dataclasses import dataclass
from functools import lru_cache
import io
import json
from pathlib import Path
import subprocess
import sys
import tokenize

from tree_sitter_language_pack import get_parser

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED_DIRS = ('reference/legacy/',)
EXCLUDED_FILES = {'docs/assets/javascripts/mermaid.min.js', 'docs/quality/corpus_overview_report.html'}
DEPENDENCY_DIRS = {'node_modules', '.venv', '__pycache__', '.pytest_cache', '.cache', 'dist', 'site'}
SUFFIX_LANGUAGES = {
    '.py': 'python', '.js': 'javascript', '.mjs': 'javascript', '.cjs': 'javascript',
    '.ts': 'typescript', '.tsx': 'tsx', '.vue': 'vue', '.css': 'css', '.html': 'html',
    '.sh': 'bash', '.yaml': 'yaml', '.yml': 'yaml', '.toml': 'toml', '.sql': 'sql',
    '.ini': 'ini', '.service': 'ini', '.timer': 'ini', '.mako': 'mako',
    '.json': 'json', '.webmanifest': 'json', '.svg': 'xml',
}
NON_SOURCE = {'.md', '.lock', '.png', '.zip', '.sha256', '.mmd'}


@dataclass(frozen=True)
class Comment:
    start: int
    end: int
    language: str
    text: str
    necessary: bool = False
    reason: str = ''
    removable: bool = True


@lru_cache(maxsize=None)
def parser(language):
    return get_parser(language)


def language_for(path: str) -> str | None:
    p = Path(path)
    if p.is_absolute() or '..' in p.parts:
        raise ValueError('source path must stay relative to repository')
    if any(part in DEPENDENCY_DIRS for part in p.parts) or (path in EXCLUDED_FILES or any(path.startswith(prefix) for prefix in EXCLUDED_DIRS)):
        return None
    if p.name == 'package-lock.json' or path.startswith('docs/assets/diagrams/') and p.suffix == '.svg':
        return None
    if p.name in {'.gitignore', '.ignore'}:
        return 'gitignore'
    if p.name.startswith('Dockerfile'):
        return 'dockerfile'
    if p.name in {'Makefile', 'GNUmakefile'} or p.suffix == '.mk':
        return 'make'
    if p.name in {'Caddyfile', 'Caddyfile.local'}:
        return 'caddy'
    if p.name == '.env.example':
        return 'bash'
    if p.name.startswith('requirements') and p.suffix == '.txt':
        return 'requirements'
    if p.suffix in NON_SOURCE:
        return None
    if p.suffix in SUFFIX_LANGUAGES:
        return SUFFIX_LANGUAGES[p.suffix]
    raise ValueError(f'engineering file type needs a parser: {path}')


def walk(node):
    yield node
    for child in node.children:
        yield from walk(child)


def necessary_comment(data: bytes, start: int, end: int, language: str) -> tuple[bool, str]:
    raw = data[start:end]
    interpreters = {
        'python': b'#!/usr/bin/env python3',
        'bash': b'#!/usr/bin/env bash',
        'javascript': b'#!/usr/bin/env node',
    }
    if start == 0 and raw == interpreters.get(language):
        return True, 'verified interpreter directive'
    if language == 'python' and data[:start].count(b'\n') < 2 and raw == b'# -*- coding: utf-8 -*-':
        encoding, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
        if encoding == 'utf-8':
            return True, 'verified Python UTF-8 encoding declaration'
    if language in {'javascript', 'typescript', 'tsx'}:
        if raw.startswith(b'/**'):
            doc = parser('jsdoc').parse(raw)
            tags = [n for n in walk(doc.root_node) if n.type == 'tag_name']
            names = {raw[n.start_byte:n.end_byte] for n in tags}
            supported = {b'@param', b'@returns'}
            if tags and names <= supported and not doc.root_node.has_error:
                tree = parser(language).parse(data)
                comment = next((n for n in walk(tree.root_node) if n.start_byte == start and n.end_byte == end and n.type == 'comment'), None)
                following = comment.next_named_sibling if comment else None
                if following and following.type == 'export_statement':
                    following = following.child_by_field_name('declaration')
                if following and following.type == 'function_declaration':
                    parameters = following.child_by_field_name('parameters')
                    declared = set()
                    for parameter in parameters.named_children:
                        pattern = parameter.child_by_field_name('pattern')
                        if pattern and pattern.type == 'identifier':
                            declared.add(data[pattern.start_byte:pattern.end_byte])
                        elif parameter.type == 'identifier':
                            declared.add(data[parameter.start_byte:parameter.end_byte])
                    documented = []
                    valid = True
                    for tag in [n for n in doc.root_node.named_children if n.type == 'tag']:
                        kind = next(n for n in tag.named_children if n.type == 'tag_name')
                        if raw[kind.start_byte:kind.end_byte] == b'@param':
                            identifier = next((n for n in tag.named_children if n.type == 'identifier'), None)
                            if identifier is None:
                                valid = False
                            else:
                                documented.append(raw[identifier.start_byte:identifier.end_byte])
                    if valid and set(documented) <= declared and len(documented) == len(set(documented)):
                        return True, 'parsed JSDoc signature with matching function parameters'
    return False, ''


def _comment(data, start, end, language):
    necessary, reason = necessary_comment(data, start, end, language)
    return Comment(start, end, language, data[start:end].decode('utf-8'), necessary, reason)


def _python_comments(data, validate=True):
    if validate:
        ast.parse(data)
    lines = data.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    text_lines = data.decode('utf-8-sig').splitlines(keepends=True)
    result = []
    for token in tokenize.tokenize(io.BytesIO(data).readline):
        if token.type != tokenize.COMMENT:
            continue
        row, column = token.start
        start = offsets[row - 1] + len(text_lines[row - 1][:column].encode('utf-8'))
        end = start + len(token.string.encode('utf-8'))
        result.append(_comment(data, start, end, 'python'))
    return result


def _caddy_comments(data):
    text = data.decode('utf-8')
    offsets = [0]
    for char in text:
        offsets.append(offsets[-1] + len(char.encode('utf-8')))
    result = []
    i = 0
    while i < len(text):
        if text[i].isspace():
            i += 1
            continue
        if text[i] == '#':
            end = text.find('\n', i)
            if end < 0:
                end = len(text)
            result.append(_comment(data, offsets[i], offsets[end], 'caddy'))
            i = end
            continue
        if text[i] in {'"', '`'}:
            quote = text[i]
            i += 1
            closed = False
            while i < len(text):
                if quote == '"' and text[i:i + 2] in {'\\"', '\\\\'}:
                    i += 2
                    continue
                if text[i] == quote:
                    i += 1
                    closed = True
                    break
                i += 1
            if not closed:
                raise ValueError('unterminated Caddy string')
            continue
        start = i
        while i < len(text) and not text[i].isspace():
            i += 1
        token = text[start:i]
        if token.startswith('<<') and i < len(text) and text[i] in {'\r', '\n'}:
            marker = token[2:]
            if not marker or not all(c.isascii() and (c.isalnum() or c in {'-', '_'}) for c in marker):
                raise ValueError('invalid Caddy heredoc marker')
            newline = text.find('\n', i)
            if newline < 0:
                raise ValueError('unterminated Caddy heredoc')
            i = newline + 1
            while i < len(text):
                end = text.find('\n', i)
                if end < 0:
                    end = len(text)
                line = text[i:end]
                i = end + 1
                if line.strip() == marker:
                    break
            else:
                raise ValueError('unterminated Caddy heredoc')
    return result


def _mako_comments(data):
    from mako.lexer import Lexer
    from mako import parsetree
    text = data.decode('utf-8')
    offsets = [0]
    for line in text.splitlines(keepends=True):
        offsets.append(offsets[-1] + len(line))
    result = []
    projected = bytearray(data)
    nodes = Lexer(text).parse().nodes
    for index, node in enumerate(nodes):
        pos = offsets[node.lineno - 1] + node.pos - 1
        start = len(text[:pos].encode('utf-8'))
        if isinstance(node, parsetree.Comment):
            marker = b'</%doc>' if data[start:].startswith(b'<%doc>') else b'\n'
            end = data.find(marker, start)
            end = len(data) if end < 0 else end + len(marker)
            result.append(_comment(data, start, end, 'mako'))
            projected[start:end] = bytes(char if char in (10, 13) else 32 for char in data[start:end])
        elif isinstance(node, parsetree.Expression):
            following = nodes[index + 1] if index + 1 < len(nodes) else None
            end_pos = offsets[following.lineno - 1] + following.pos - 1 if following else len(text)
            end = len(text[:end_pos].encode('utf-8'))
            if not data[start:end].endswith(b'}'):
                raise ValueError('Mako expression needs an exact source span')
            projected[start:end] = bytes(char if char in (10, 13) else 88 for char in data[start:end])
        elif isinstance(node, parsetree.Code):
            body = start + (3 if node.ismodule else 2)
            end = data.find(b'%>', body)
            if end < 0:
                raise ValueError('unterminated Mako code block')
            result.extend(_shift(_python_comments(data[body:end], validate=False), body))
            projected[start:end + 2] = bytes(char if char in (10, 13) else 32 for char in data[start:end + 2])
        elif isinstance(node, parsetree.ControlLine):
            end = data.find(b'\n', start)
            end = len(data) if end < 0 else end
            projected[start:end] = b' ' * (end - start)
        elif not isinstance(node, parsetree.Text):
            raise ValueError(f'Mako source node needs comment handling: {type(node).__name__}')
    result.extend(_python_comments(bytes(projected), validate=False))
    return result


def _shift(comments, offset):
    return [Comment(c.start + offset, c.end + offset, c.language, c.text, c.necessary, c.reason, c.removable) for c in comments]


def _embedded(data, node, language, context):
    result = []
    if language in {'vue', 'html'} and node.type in {'script_element', 'style_element'}:
        body = next((n for n in node.children if n.type == 'raw_text'), None)
        if body:
            opening = data[node.start_byte:body.start_byte]
            nested = 'css' if node.type == 'style_element' else 'typescript' if b'lang="ts"' in opening or b"lang='ts'" in opening else 'javascript'
            result.extend(_shift(_collect(data[body.start_byte:body.end_byte], nested, context), body.start_byte))
    if language == 'make' and node.type == 'shell_text':
        body = bytearray(data[node.start_byte:node.end_byte])
        for child in node.children:
            if child.type in {'function_call', 'variable_reference'}:
                start, end = child.start_byte - node.start_byte, child.end_byte - node.start_byte
                body[start:end] = b'X' * (end - start)
        result.extend(_shift(_collect(bytes(body), 'bash'), node.start_byte))
    if language == 'dockerfile' and node.type == 'shell_command':
        body = data[node.start_byte:node.end_byte]
        result.extend(_shift(_collect(body, 'bash'), node.start_byte))
    if language == 'bash' and node.type == 'redirected_statement':
        command = node.child_by_field_name('body')
        name = command.child_by_field_name('name') if command and command.type == 'command' else None
        executable = data[name.start_byte:name.end_byte].rsplit(b'/', 1)[-1] if name else b''
        nested = {b'python': 'python', b'python3': 'python', b'node': 'javascript', b'bash': 'bash', b'sh': 'bash', b'psql': 'sql'}.get(executable)
        if nested:
            for body in [n for n in walk(node) if n.type == 'heredoc_body']:
                result.extend(_shift(_collect(data[body.start_byte:body.end_byte], nested, context), body.start_byte))
    if language == 'make' and node.type == 'shell_function':
        body = next(n for n in node.children if n.type == 'shell_command')
        result.extend(_shift(_collect(data[body.start_byte:body.end_byte], 'bash', context), body.start_byte))
    if language == 'yaml' and context.startswith('.github/workflows/') and node.type == 'block_mapping_pair':
        key = node.child_by_field_name('key')
        value = node.child_by_field_name('value')
        if key and value and data[key.start_byte:key.end_byte] == b'run':
            scalar = next((n for n in walk(value) if n.type == 'block_scalar'), None)
            mapping = node.parent
            shell = 'bash'
            for pair in mapping.named_children:
                if pair.type != 'block_mapping_pair':
                    continue
                sibling_key = pair.child_by_field_name('key')
                sibling_value = pair.child_by_field_name('value')
                if sibling_key and sibling_value and data[sibling_key.start_byte:sibling_key.end_byte] == b'shell':
                    shell = data[sibling_value.start_byte:sibling_value.end_byte].strip(b'\"\'').decode().split()[0]
            nested = {'bash': 'bash', 'sh': 'bash', 'python': 'python', 'python3': 'python', 'node': 'javascript', 'pwsh': 'powershell'}.get(shell)
            if nested is None:
                raise ValueError(f'workflow shell needs a parser: {shell}')
            if scalar and data[scalar.start_byte:scalar.start_byte + 1] == b'|':
                start = data.find(b'\n', scalar.start_byte) + 1
                body = data[start:scalar.end_byte]
                lines = body.splitlines(keepends=True)
                indent = min((len(line) - len(line.lstrip(b' ')) for line in lines if line.strip()), default=0)
                shifted = b''.join(line[indent:] if line.strip() else line for line in lines)
                offsets = []
                cursor = start
                for line in lines:
                    prefix = indent if line.strip() else 0
                    offsets.extend(range(cursor + prefix, cursor + len(line)))
                    cursor += len(line)
                for c in _collect(shifted, nested, context):
                    result.append(Comment(offsets[c.start], offsets[c.end - 1] + 1, c.language, c.text, c.necessary, c.reason, c.removable))
            else:
                import yaml
                decoded = yaml.safe_load(data[value.start_byte:value.end_byte])
                if not isinstance(decoded, str):
                    raise ValueError('workflow run value must be a string')
                for c in _collect(decoded.encode('utf-8'), nested, context):
                    result.append(Comment(value.start_byte, value.end_byte, c.language, c.text, c.necessary, c.reason, False))
    return result


def _collect(data: bytes, language: str, context: str = '') -> list[Comment]:
    if language == 'python':
        return _python_comments(data)
    if language == 'caddy':
        return _caddy_comments(data)
    if language == 'mako':
        return _mako_comments(data)
    tree = parser(language).parse(data)
    if tree.root_node.has_error:
        error = next((n for n in walk(tree.root_node) if n.type == 'ERROR' or n.is_missing), tree.root_node)
        raise ValueError(f'{language} parse error at {error.start_point.row + 1}:{error.start_point.column + 1}')
    result = []
    for node in walk(tree.root_node):
        if node.type in {'comment', 'line_comment', 'block_comment', 'hash_bang_line', 'Comment'}:
            result.append(_comment(data, node.start_byte, node.end_byte, language))
        result.extend(_embedded(data, node, language, context))
    return result


def collect_comments(path: str, data: bytes) -> list[Comment]:
    language = language_for(path)
    if language is None:
        return []
    unique = {(c.start, c.end): c for c in _collect(data, language, path)}
    result = sorted(unique.values(), key=lambda c: c.start)
    if path == 'apps/web/src/vite-env.d.ts':
        result = [Comment(c.start, c.end, c.language, c.text, True, 'Vite client ambient types required by import.meta.env')
                  if c.start == 0 and c.text == '/// <reference types="vite/client" />' else c for c in result]
    return result


def check_files(root: Path, relative_paths: list[str]) -> list[str]:
    errors = []
    for path in relative_paths:
        try:
            if language_for(path) is None:
                continue
            data = (root / path).read_bytes()
            for c in collect_comments(path, data):
                if not c.necessary:
                    line = data[:c.start].count(b'\n') + 1
                    errors.append(f'{path}:{line}: ordinary comment is forbidden ({c.language})')
        except (OSError, ValueError, SyntaxError, tokenize.TokenError) as exc:
            errors.append(f'{path}: comment check failed: {exc}')
    return errors


def strip_comments(path: str, data: bytes) -> tuple[bytes, list[Comment]]:
    ordinary = [c for c in collect_comments(path, data) if not c.necessary]
    if any(not c.removable for c in ordinary):
        raise ValueError('encoded or folded workflow comment needs explicit source edit')
    result = data
    for c in reversed(ordinary):
        if c.language in {'html', 'vue', 'mako', 'xml'}:
            replacement = b''
        else:
            replacement = b''.join(bytes([char]) for char in data[c.start:c.end] if char in (10, 13))
            if c.language in {'javascript', 'typescript', 'tsx', 'css', 'sql'} and not replacement:
                replacement = b' '
        result = result[:c.start] + replacement + result[c.end:]
    collect_comments(path, result)
    return result, ordinary


def main():
    argp = argparse.ArgumentParser(description=__doc__)
    argp.add_argument('paths', nargs='*')
    argp.add_argument('--root', type=Path, default=ROOT)
    argp.add_argument('--files-from', type=Path)
    argp.add_argument('--json', action='store_true')
    args = argp.parse_args()
    paths = args.paths
    if args.files_from:
        paths += [p for p in args.files_from.read_text().split('\0') if p]
    if not paths:
        paths = subprocess.check_output(['git', '-C', str(args.root), 'ls-files', '-z', '--cached', '--others', '--exclude-standard']).decode().split('\0')
        paths = sorted(set(p for p in paths if p))
    errors = check_files(args.root, paths)
    print(json.dumps(errors, ensure_ascii=False) if args.json else '\n'.join(errors) if errors else f'COMMENT_POLICY_OK: {len(paths)} paths')
    return bool(errors)


if __name__ == '__main__':
    sys.exit(main())
