from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))
import k12100_report_runner as runner


class ReflectionBrowserTest(unittest.TestCase):
    def test_exact_selector(self):
        subprocess.run(["node", "--input-type=module", "-e", NODE_CASES], cwd=ROOT, check=True)

    def test_list_cache_survives_navigation_reset(self):
        subprocess.run(["node", "--input-type=module", "-e", CACHE_CASES], cwd=ROOT, check=True)

    def test_host_adapter_reuses_collector(self):
        target = {"exam_name": "Synthetic exam", "exam_date": "2026-10-10", "external_exam_id": "E1"}
        cfg = Path("/synthetic/private")
        bundle = {"status": "collected", "exams": []}
        creds = {"K12100_USERNAME": "fake", "K12100_PASSWORD": "fake"}
        with patch.object(runner.backfill, "parse_secure_env_file", return_value=creds) as load, \
                patch.object(runner.backfill, "_collect_with_browser", return_value=bundle) as collect:
            self.assertEqual(runner.collect_reflection(cfg, target), (bundle, None))
            load.assert_called_once_with(cfg / "k12100.env")
            collect.assert_called_once_with(config_dir=cfg, creds=creds, exam_keyword="Synthetic exam",
                max_exams=1, fetch_card_images=False, headless=True, exact_exam_date="2026-10-10", external_exam_id="E1")

    def test_host_adapter_preserves_circuit_breaker(self):
        target = {"exam_name": "Synthetic exam", "exam_date": "2026-10-10", "external_exam_id": "E1"}
        for code in ("K12100_LOGIN_REQUIRED", "K12100_CIRCUIT_BREAKER", "K12100_BROWSER_FAILED", "UNEXPECTED"):
            with patch.object(runner.backfill, "parse_secure_env_file", return_value={}), \
                    patch.object(runner.backfill, "_collect_with_browser", side_effect=RuntimeError(code + ": fake")):
                expected = code if code in runner.exchange._ERRORS else "K12100_BROWSER_FAILED"
                self.assertEqual(runner.collect_reflection(Path("/synthetic/private"), target), (None, expected))


NODE_CASES = "import assert from 'node:assert/strict'\nimport { selectExactReflectionCard as select, assertSafeReflectionQuestionIds as safe } from './scripts/k12100_reflection_target.mjs'\nconst title = 'Synthetic exam'\nconst args = {examKeyword:title, examDate:'2026-10-10', externalExamId:'E1', maxExams:1, fetchCardImages:false}\nconst row = {examName:title, examDate:'2026-10-10', _id:'E1'}\nconst card = title + '\\n考试时间:2026-10-10'\nassert.deepEqual(select([row], [card], args), {index:0, examName:title, examDate:'2026-10-10', externalId:'E1'})\nassert.equal(select([{examData:row}], ['Different exam', card], args).index, 1)\nassert.equal(select([{...row, examDate:'2026-09-10'}, row], [card], args).externalId, 'E1')\nassert.equal(select([{...row, examDate:null}], [card], args).examDate, '2026-10-10')\nfor (const [rows,cards,opts] of [\n  [[row], [card,card], args],\n  [[row,row], [card], args],\n  [[row,{...row,examDate:'2026-09-10'}], [title], args],\n  [[{...row,_id:'wrong'}],[card],args],\n  [[{...row,examDate:'2026-11-10'}],[card],args],\n  [[row],[title+'\\n考试时间:2026-11-10'],args],\n  [[row],[title+' other'],args],\n  [[{...row,examDate:null}],[title],args],\n  [[row],[card],{...args,fetchCardImages:true}],\n  [[row],[card],{...args,examDate:'2026-02-30'}],\n  [[{...row,_id:2109558020214190082}],[card],args],\n  [[{...row,examTime:'2026-10-11'}],[card],args],\n]) assert.throws(()=>select(rows,cards,opts),/REFLECTION_/)\nsafe([{id:'2109558020214190082'}],[{questionVOS:[{questionId:'2109558020214190082'}]}])\nassert.throws(()=>safe([{id:2109558020214190082}],[]),/REFLECTION_UNSAFE_ID/)\nassert.throws(()=>safe([],[{questionVOS:[{questionId:2109558020214190082}]}]),/REFLECTION_UNSAFE_ID/)\nconsole.log('REFLECTION_EXACT_TARGET_TESTS_OK')\n"


CACHE_CASES = "import assert from 'node:assert/strict'\nimport fs from 'node:fs'\nimport { selectExactReflectionCard } from './scripts/k12100_reflection_target.mjs'\nconst source = fs.readFileSync('./scripts/k12100_browser.mjs', 'utf8')\nconst matches = [...source.matchAll(/^async function findReflectionCard\\(page, state, args\\) \\{[\\s\\S]*?^\\}/gm)]\nassert.equal(matches.length, 1)\nconst find = new Function('selectExactReflectionCard', matches[0][0] + '\\nreturn findReflectionCard')(selectExactReflectionCard)\nconst args = {examKeyword:'Synthetic exam', examDate:'2026-10-10', externalExamId:'E1', maxExams:1, fetchCardImages:false}\nconst row = {examData:{_id:'E1', examName:'Synthetic exam', examDate:'2026-10-10'}}\nconst other = {examData:{_id:'E2', examName:'Other exam', examDate:'2026-11-12'}}\nconst cards = ['Synthetic exam\\n考试时间:2026-10-10', 'Other exam\\n考试时间:2026-11-12']\nconst page = texts => ({locator: selector => {assert.equal(selector,'.list_item'); return {allInnerTexts:async()=>texts}}})\nconst record = rows => ({url:'https://example.invalid/queryStudentExamDataList',data:{data:{examData:rows}}})\nconst state = (history,active=[]) => ({xhrRecords:history,collectBucket:active})\nconst expected = {index:0,examName:'Synthetic exam',examDate:'2026-10-10',externalId:'E1'}\nassert.deepEqual(await find(page(cards),state([record([row,other])]),args),expected)\nassert.deepEqual(await find(page(cards),state([record([other]),record([row,other]),{url:'https://example.invalid/other',data:{}}]),args),expected)\nassert.deepEqual(await find(page([...cards].reverse()),state([record([row,other])]),args),{...expected,index:1})\nawait assert.rejects(find(page(cards),state([]),args),/REFLECTION_EXAM_NOT_UNIQUE/)\nawait assert.rejects(find(page(cards),state([record([row,other]),record([other])]),args),/REFLECTION_EXAM_NOT_UNIQUE/)\nawait assert.rejects(find(page(cards),state([record([row,row])]),args),/REFLECTION_EXAM_NOT_UNIQUE/)\nawait assert.rejects(find(page([cards[0],cards[0]]),state([record([row])]),args),/REFLECTION_CARD_NOT_UNIQUE/)\nawait assert.rejects(find(page(cards),state([record([{examData:{...row.examData,_id:'WRONG'}}])]),args),/REFLECTION_EXAM_NOT_UNIQUE/)\nawait assert.rejects(find(page(cards),state([record([{examData:{...row.examData,examDate:'2026-10-11'}}])]),args),/REFLECTION_EXAM_NOT_UNIQUE/)\nawait assert.rejects(find(page([cards[0].replace('2026-10-10','2026-10-11')]),state([record([row])]),args),/REFLECTION_CARD_NOT_UNIQUE/)\nconsole.log('D7C_LIST_CACHE_REGRESSION_OK cases=10')\n"


if __name__ == "__main__":
    unittest.main(verbosity=2)
