"""Regression cases for parser-based ordinary-comment enforcement."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import check_comments as policy


@pytest.mark.parametrize(('path', 'source'), [
    ('sample.py', 'value = 1  # ordinary\n'),
    ('sample.js', 'const value = 1 // ordinary\n'),
    ('sample.ts', 'const value: number = 1 /* ordinary */\n'),
    ('sample.vue', '<template><p>value</p><!-- ordinary --></template>\n'),
    ('sample.vue', '<script setup lang="ts">\nconst value = 1 // ordinary\n</script>\n'),
    ('sample.vue', '<style>p { color: red; /* ordinary */ }</style>\n'),
    ('sample.css', 'p { color: red; /* ordinary */ }\n'),
    ('sample.html', '<p>value</p><!-- ordinary -->\n'),
    ('sample.sh', 'printf value # ordinary\n'),
    ('sample.yaml', 'key: value # ordinary\n'),
    ('sample.toml', 'key = "value" # ordinary\n'),
    ('sample.sql', 'SELECT 1; -- ordinary\n'),
    ('Dockerfile', 'FROM scratch\n# ordinary\n'),
    ('Makefile', 'target:\n\tprintf value # ordinary\n'),
    ('sample.ini', '[section]\n# ordinary\nkey=value\n'),
    ('sample.service', '[Unit]\n# ordinary\nDescription=value\n'),
    ('Caddyfile', ':8080 {\n# ordinary\nrespond "value"\n}\n'),
    ('.env.example', 'KEY=value # ordinary\n'),
    ('.gitignore', '# ordinary\n.cache/\n'),
    ('requirements-tools.txt', 'pytest==9.0.2 # ordinary\n'),
    ('sample.py.mako', '## ordinary\nvalue = ${value}\n'),
    ('.github/workflows/sample.yml', 'jobs:\n  test:\n    steps:\n      - run: |\n          printf value # ordinary\n'),
    ('sample.html', '<script>const value=1 // ordinary\n</script>\n'),
    ('Dockerfile', 'FROM scratch\nRUN printf value # ordinary\n'),
])
def test_ordinary_comment_is_rejected_and_cleanup_parses(path, source, tmp_path):
    data = source.encode()
    ordinary = [c for c in policy.collect_comments(path, data) if not c.necessary]
    assert ordinary
    target = tmp_path / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    assert policy.check_files(tmp_path, [path])
    cleaned, removed = policy.strip_comments(path, data)
    assert removed == ordinary
    target.write_bytes(cleaned)
    assert policy.check_files(tmp_path, [path]) == []


@pytest.mark.parametrize(('path', 'source'), [
    ('sample.py', '"""A runtime docstring with # and https://example.org."""\nvalue = "# text"\n'),
    ('sample.js', 'const url = "https://example.org/#value"\nconst pattern = /https?:\\/\\//\nconst text = `/* text */`\n'),
    ('sample.ts', '/** @param value input\n * @returns output */\nfunction identity(value: string): string { return value }\n'),
    ('sample.vue', '<script setup lang="ts">const value = "https://example.org"</script><template><p>{{ value }}</p></template>'),
    ('sample.css', 'p { color: #fff; background: url("https://example.org"); }\n'),
    ('sample.sh', 'printf "%s" "# string"\ncat <<\'TEXT\'\n# ordinary text within data\nTEXT\n'),
    ('sample.yaml', 'url: "https://example.org/#text"\ntext: |\n  # ordinary scalar data\n'),
    ('sample.toml', 'url = "https://example.org/#text"\n'),
    ('Caddyfile', ':8080 {\nrespond "# data"\nrespond `# raw data`\n}\n'),
    ('sample.py', '#!/usr/bin/env python3\n# -*- coding: utf-8 -*-\nvalue = 1\n'),
    ('sample.sh', '#!/usr/bin/env bash\nprintf value\n'),
    ('apps/web/src/vite-env.d.ts', '/// <reference types="vite/client" />\n'),
])
def test_strings_and_effective_metadata_are_preserved(path, source):
    data = source.encode()
    assert all(c.necessary for c in policy.collect_comments(path, data))
    assert policy.strip_comments(path, data) == (data, [])


def test_plain_jsdoc_shape_is_not_an_exception():
    comments = policy.collect_comments('sample.ts', b'/** ordinary explanation */\nconst value = 1\n')
    assert len(comments) == 1
    assert not comments[0].necessary


def test_jsdoc_tags_without_declaration_are_not_an_exception():
    comments = policy.collect_comments('sample.ts', b'/** @param value input */\nconsole.log(1)\n')
    assert len(comments) == 1
    assert not comments[0].necessary


def test_parse_failure_and_unknown_engineering_type_fail_closed(tmp_path):
    (tmp_path / 'bad.py').write_text('def (\n')
    (tmp_path / 'sample.unknown').write_text('value')
    assert len(policy.check_files(tmp_path, ['bad.py', 'sample.unknown'])) == 2


def test_html_comment_cleanup_does_not_add_rendered_spacing():
    source = b'<p>A</p><!-- explanatory comment --><p>B</p>'
    cleaned, _ = policy.strip_comments('sample.html', source)
    assert cleaned == b'<p>A</p><p>B</p>'


def test_js_multiline_comment_preserves_automatic_semicolon_insertion():
    source = b'function value() { return /* first\nsecond */ 1 }\n'
    cleaned, _ = policy.strip_comments('sample.js', source)
    assert cleaned.count(b'\n') == source.count(b'\n')


def test_docstring_is_not_reclassified_as_comment():
    assert policy.collect_comments('sample.py', b'"""# runtime docstring"""\n') == []


def test_compiler_directive_requires_verified_path_and_exact_content():
    directive = b'/// <reference types="vite/client" />\n'
    assert not policy.collect_comments('sample.ts', directive)[0].necessary
    changed = b'/// <reference types="other-package" />\n'
    assert not policy.collect_comments('apps/web/src/vite-env.d.ts', changed)[0].necessary
    assert not policy.collect_comments('sample.ts', b'const value = /*#__PURE__*/ identity(1)\n')[0].necessary


def test_owned_docs_assets_are_checked():
    assert policy.collect_comments('docs/assets/javascripts/owned.js', b'// ordinary\n')[0].necessary is False
    assert policy.language_for('docs/assets/javascripts/mermaid.min.js') is None


@pytest.mark.parametrize('source', [
    '/** @param x ordinary explanation */ export const answer = 1\n',
    '/** @param missing ordinary explanation */ export function answer() { return 1 }\n',
    '/** @type {number} ordinary explanation */ export const answer = 1\n',
    '/** @param value first\n * @param value second */ function answer(value: string) { return value }\n',
])
def test_jsdoc_cannot_disguise_ordinary_comment_or_unknown_parameter(source):
    assert not policy.collect_comments('sample.ts', source.encode())[0].necessary


@pytest.mark.parametrize('scalar', [
    "'printf value # ordinary'",
    '"printf value \\u0023 ordinary"',
    '>\n          printf value # ordinary\n          printf other',
])
def test_workflow_encoded_and_folded_run_comments_are_rejected(scalar):
    source = 'jobs:\n  test:\n    steps:\n      - run: ' + scalar + '\n'
    assert any(not c.necessary for c in policy.collect_comments('.github/workflows/sample.yml', source.encode()))


def test_non_workflow_run_key_is_data():
    source = b"run: 'printf value # ordinary data'\n"
    assert policy.collect_comments('sample.yml', source) == []


def test_workflow_python_shell_and_executed_heredoc_are_checked():
    python = b'jobs:\n  test:\n    steps:\n      - shell: python\n        run: |\n          print(1) # ordinary\n'
    assert any(not c.necessary for c in policy.collect_comments('.github/workflows/sample.yml', python))
    heredoc = b"python - <<'PY'\n# ordinary\nprint(1)\nPY\n"
    assert any(not c.necessary for c in policy.collect_comments('sample.sh', heredoc))


def test_make_expansions_and_shell_function_are_distinguished():
    source = b'target:\n\tprintf value $(if $(BASE),--base "$(BASE)",) # ordinary\n'
    assert any(not c.necessary for c in policy.collect_comments('Makefile', source))
    assert any(not c.necessary for c in policy.collect_comments('Makefile', b'VALUE := $(shell printf value # ordinary)\n'))


def test_workflow_blank_lines_preserve_comment_offsets():
    source = b'jobs:\n  test:\n    steps:\n      - run: |\n          printf value\n\n          printf other # ordinary\n'
    cleaned, _ = policy.strip_comments('.github/workflows/sample.yml', source)
    assert b'printf other ' in cleaned
    assert b'# ordinary' not in cleaned


def test_caddy_token_boundaries_heredoc_and_unicode_whitespace():
    source = b':8080 {\nrespond https://example.org/#fragment\nrespond <<TEXT\n# ordinary data\nTEXT\n}\n'
    assert policy.collect_comments('Caddyfile', source) == []
    source = ':8080 {\nrespond value\u00a0# ordinary\n}\n'.encode()
    assert not policy.collect_comments('Caddyfile', source)[0].necessary


@pytest.mark.parametrize(('source', 'expected'), [
    ('value=1\n## ordinary\nvalue=${value}\n', 'value=1\nvalue=${value}\n'),
    ('<%doc>ordinary\ncomment</%doc>\nvalue=1\n', '\nvalue=1\n'),
])
def test_mako_comment_source_spans_preserve_rendered_text(source, expected):
    cleaned, _ = policy.strip_comments('script.py.mako', source.encode())
    assert cleaned.decode() == expected


def test_mako_generated_python_and_executed_python_blocks_are_checked():
    for source in [b'value=${value} # ordinary\n', b'<%\n# ordinary\nvalue=1\n%>\n']:
        assert any(not c.necessary for c in policy.collect_comments('script.py.mako', source))


@pytest.mark.parametrize(('path', 'source'), [
    ('sample.py', '#! ordinary explanation\nvalue = 1\n'),
    ('sample.py', '# ordinary explanation coding: utf-8\nvalue = 1\n'),
    ('sample.py', '#!/usr/bin/env python3 ordinary explanation\nvalue = 1\n'),
    ('sample.py', '# -*- coding: utf-8 -*- ordinary explanation\nvalue = 1\n'),
])
def test_necessary_directives_cannot_carry_ordinary_explanation(path, source):
    assert not policy.collect_comments(path, source.encode())[0].necessary


@pytest.mark.parametrize(('path', 'source'), [
    ('sample.json', '{"value": 1 // ordinary\n}'),
    ('sample.webmanifest', '{"value": 1 /* ordinary */}'),
    ('sample.svg', '<svg><!-- ordinary --><path /></svg>'),
])
def test_owned_json_manifest_and_svg_comments_are_rejected(path, source):
    assert any(not c.necessary for c in policy.collect_comments(path, source.encode()))


@pytest.mark.parametrize(('path', 'source'), [
    ('sample.json', '{"url":"https://example.org/#fragment", "text":"/* data */"}'),
    ('sample.webmanifest', '{"start_url":"https://example.org/#fragment"}'),
    ('sample.svg', '<svg xmlns="http://www.w3.org/2000/svg"><a href="https://example.org/#fragment" /></svg>'),
])
def test_json_and_svg_urls_are_not_comments(path, source):
    assert policy.collect_comments(path, source.encode()) == []


def test_generated_svg_and_npm_lock_are_excluded_without_excluding_owned_assets():
    assert policy.language_for('apps/web/package-lock.json') is None
    assert policy.language_for('docs/assets/diagrams/architecture.svg') is None
    assert policy.language_for('apps/web/public/icon.svg') == 'xml'
    assert policy.language_for('docs/assets/owned.svg') == 'xml'


@pytest.mark.parametrize("name", ["docs/quality/corpus_overview_report.html_helpers.py", "docs/assets/javascripts/mermaid.min.js_helpers.py"])
def test_generated_and_vendor_exclusions_are_exact_files(tmp_path, name):
    target = tmp_path / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("# ordinary\nvalue = 1\n")
    assert policy.language_for(name) == "python"
    assert policy.check_files(tmp_path, [name])
