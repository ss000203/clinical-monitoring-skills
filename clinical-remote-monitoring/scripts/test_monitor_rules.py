#!/usr/bin/env python3
import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_descriptions
import monitor


def record(role, fields, rid='r1'):
    return {'rid': rid, 'role': role, 'subject': 'DEMO001', 'fields': fields}


class VaccinationWindowTest(unittest.TestCase):
    def vaccines(self):
        return [
            record('vac', {'是否完成接种': '是', '接种时间': '2030-01-01 09:00', '剂次': '1'}, 'v1'),
            record('vac', {'是否完成接种': '是', '接种时间': '2030-02-01 09:00', '剂次': '2'}, 'v2'),
        ]

    def test_latest_dose_and_boundaries(self):
        for date, expected_days, expected_status in (
                ('2030-02-01', 0, 'within_30d'),
                ('2030-03-02', 29, 'within_30d'),
                ('2030-03-03', 30, 'within_30d'),
                ('2030-03-04', 31, 'outside_30d')):
            with self.subTest(date=date):
                result = monitor.vaccination_window(dt.date.fromisoformat(date), self.vaccines())
                self.assertEqual(result['days_since_last_vaccination'], expected_days)
                self.assertEqual(result['status'], expected_status)
                self.assertEqual(result['last_vaccination_dose'], 2)

    def test_missing_dates_stay_unknown(self):
        result = monitor.vaccination_window(None, self.vaccines())
        self.assertEqual(result['status'], 'unknown')
        self.assertIsNone(result['in_30d'])
        result = monitor.vaccination_window(dt.date(2030, 3, 1), [])
        self.assertEqual(result['status'], 'unknown')


class PathogenBoundaryTest(unittest.TestCase):
    def test_infection_diagnosis_is_not_automatic_name_issue(self):
        for name in ('鼻病毒感染', '副流感病毒感染'):
            facts = monitor.pathogen_facts(name)
            self.assertTrue(facts['diagnosis_expression'])
            self.assertTrue(facts['pathogen_name_is_not_automatic_issue'])
            self.assertFalse(facts['pathogen_or_test_only'])

    def test_pathogen_or_test_only_requires_corroboration(self):
        for name in ('鼻病毒', '鼻病毒阳性'):
            facts = monitor.pathogen_facts(name)
            self.assertTrue(facts['pathogen_or_test_only'])
            self.assertTrue(facts['requires_clinical_corroboration_before_query'])


class CardWindowTest(unittest.TestCase):
    def setUp(self):
        self.groups = {
            'ae': [record('ae', {'发生剂次': '1', '发生阶段': '15-30天', '非征集性不良事件/SAE/AESI名称': '鼻病毒感染', '不良事件类型': '非征集性不良事件', '开始日期': '2030-02-01'}, 'ae15')],
            'med': [record('med', {'剂次': '1', '发生阶段': '0-14天', '药物通用名称': '布洛芬混悬液', '开始日期': '2030-01-05'}, 'm14')],
            'cvac': [record('cvac', {'发生剂次': '1', '阶段': '15-30天', '疫苗名称': '脊髓灰质炎灭活疫苗', '接种日期': '2030-02-01'}, 'v15')],
        }

    def card(self, ae='是', med='是', cvac='是'):
        return record('diary', {'剂次': '1', '是否发生不良事件': ae, '是否使用合并用药': med, '是否接种其他疫苗': cvac}, 'card')

    def test_diary_yes_uses_only_0_14(self):
        flags, _ = monitor.card_mismatches(self.card(), self.groups, '0-14天', 'diary')
        self.assertIn('ae', flags)  # A 15-30 day AE must not satisfy the diary.
        self.assertNotIn('med', flags)
        self.assertIn('cvac', flags)

    def test_diary_no_uses_only_0_14(self):
        flags, _ = monitor.card_mismatches(self.card(ae='否', med='否', cvac='否'), self.groups, '0-14天', 'diary')
        self.assertNotIn('ae', flags)
        self.assertIn('med', flags)
        self.assertNotIn('cvac', flags)

    def test_contact_uses_only_15_30(self):
        flags, _ = monitor.card_mismatches(self.card(ae='否', med='否', cvac='否'), self.groups, '15-30天', 'contact')
        self.assertIn('ae', flags)
        self.assertNotIn('med', flags)
        self.assertIn('cvac', flags)

    def test_duplicate_stage_columns_use_detail_phase(self):
        row = record('cvac', {'阶段': '接种其他疫苗', '阶段@S': '15-30天'}, 'dup')
        self.assertEqual(monitor.record_phase(row, '阶段'), '15-30天')

class CatalogAndRule09EngineTest(unittest.TestCase):
    def test_all_catalog_clauses_exist_in_source(self):
        catalog = monitor.load_catalog()
        self.assertGreater(len(catalog.get('entries', {})), 20)
        for key, entry in catalog['entries'].items():
            for clause in entry.get('default_clauses', []):
                with self.subTest(catalog_key=key, clause=clause['id']):
                    monitor.validate_clause(clause)


if __name__ == '__main__':
    unittest.main()
