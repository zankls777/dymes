# -*- coding: utf-8 -*-
"""EO 变更确认：对比逻辑与导出功能的离线测试。

运行前提：本地可访问 instance/app.db（生产库请勿直连，建议先拷贝副本）。
运行方式：
    python tests/test_eo_change_confirm.py
    python -m unittest tests.test_eo_change_confirm
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


class TestEoCompare(unittest.TestCase):
    """校验差异计算与 Excel 导出结构。"""

    @classmethod
    def setUpClass(cls):
        from app_factory import create_app
        cls.app = create_app()
        cls.app.config['TESTING'] = True
        cls.ctx = cls.app.app_context()
        cls.ctx.push()

    @classmethod
    def tearDownClass(cls):
        cls.ctx.pop()

    def test_index_rows_unique_keys(self):
        """同一 EO 内业务键唯一：索引后行数与原始行数一致。"""
        from models.sub_list import SubList
        from routes_eo_compare import SUB_FIELDS, SUB_KEY_FIELDS, _index_rows
        rows = SubList.query.filter(SubList.deleted == False, SubList.is_frozen == False) \
            .limit(3000).all()
        self.assertTrue(rows, '数据库中没有可用于测试的 SubList 数据')
        indexed = _index_rows(rows, SUB_KEY_FIELDS, SUB_FIELDS)
        self.assertEqual(len(indexed), len(rows))

    def test_compare_self_has_no_diff(self):
        """同一 EO 与自己对比，差异必须全为 0。"""
        from models.sub_list import SubList
        from routes_eo_compare import _compare_one
        row = SubList.query.filter(SubList.deleted == False, SubList.is_frozen == False,
                                   SubList.VehicleType.isnot(None)).first()
        self.assertIsNotNone(row)
        res = _compare_one(row.VehicleType, row.SubPno, row.EoKsc, row.EoKsc)
        for scope in ('sublist', 'usagelist'):
            self.assertEqual(sum(res[scope]['summary'].values()), 0, scope)

    def test_compare_real_multi_eo(self):
        """真实多 EO 品番：差异数量与行数口径自洽。"""
        from sqlalchemy import func
        from app_factory import db
        from models.sub_list import SubList
        from routes_eo_compare import _compare_one
        from utils.eo_utils import get_sorted_eos

        pair = db.session.query(SubList.VehicleType, SubList.SubPno,
                                func.count(func.distinct(SubList.EoKsc))) \
            .filter(SubList.deleted == False, SubList.is_frozen == False) \
            .group_by(SubList.VehicleType, SubList.SubPno) \
            .having(func.count(func.distinct(SubList.EoKsc)) > 1).first()
        if not pair:
            self.skipTest('当前数据中不存在同品番多 EO 的场景')

        vehicle, part, _ = pair
        eos = get_sorted_eos([
            r[0] for r in db.session.query(SubList.EoKsc)
            .filter(SubList.VehicleType == vehicle, SubList.SubPno == part,
                    SubList.deleted == False, SubList.is_frozen == False).distinct().all()])
        self.assertGreaterEqual(len(eos), 2)

        res = _compare_one(vehicle, part, eos[-2], eos[-1])
        sub = res['sublist']
        # 基准行数 = 删除 + 修改 + 未变；对比行数 = 新增 + 修改 + 未变
        self.assertLessEqual(sub['summary']['removed'] + sub['summary']['modified'],
                             sub['rows']['base'])
        self.assertLessEqual(sub['summary']['added'] + sub['summary']['modified'],
                             sub['rows']['compare'])
        self.assertEqual(res['base_eo'], eos[-2])
        self.assertEqual(res['compare_eo'], eos[-1])

    def test_include_frozen_expands_scope(self):
        """开启「包含冻结数据」后：覆盖的 EO 数量与行数不会减少。"""
        from sqlalchemy import func
        from app_factory import db
        from models.sub_list import SubList
        from routes_eo_compare import _compare_one, _fetch

        # 找一个含冻结历史版本、且冻结行数明显多于活跃行数的车种+品番组合
        pair = db.session.query(SubList.VehicleType, SubList.SubPno) \
            .filter(SubList.deleted == False, SubList.is_frozen == True) \
            .group_by(SubList.VehicleType, SubList.SubPno).first()
        if not pair:
            self.skipTest('当前数据中不存在冻结的历史数据')

        vehicle, part = pair
        active_rows = len(_fetch(SubList, vehicle, part, 'x', include_frozen=False))  # 占位，仅验证不报错
        self.assertEqual(active_rows, 0)  # EO 不存在时应为空

        eos = [r[0] for r in db.session.query(SubList.EoKsc)
               .filter(SubList.VehicleType == vehicle, SubList.SubPno == part,
                       SubList.deleted == False).distinct().all()]
        if len(eos) < 2:
            self.skipTest('该品番的 EO 数量不足以对比')

        base_eo, cmp_eo = eos[0], eos[1]
        only_active = _compare_one(vehicle, part, base_eo, cmp_eo, include_frozen=False)
        with_frozen = _compare_one(vehicle, part, base_eo, cmp_eo, include_frozen=True)

        # 含冻结的行数必然 >= 仅活跃
        self.assertGreaterEqual(with_frozen['sublist']['rows']['base'],
                                only_active['sublist']['rows']['base'])
        self.assertGreaterEqual(with_frozen['sublist']['rows']['compare'],
                                only_active['sublist']['rows']['compare'])
        self.assertGreaterEqual(with_frozen['usagelist']['rows']['base'],
                                only_active['usagelist']['rows']['base'])

    def test_include_frozen_keeps_keys_unique(self):
        """含冻结口径下匹配键不重复：索引后行数仍等于原始行数。"""
        from models.sub_list import SubList
        from models.usage_list import UsageList
        from routes_eo_compare import (SUB_FIELDS, SUB_KEY_FIELDS, USE_FIELDS,
                                       USE_KEY_FIELDS, _fetch, _index_rows)
        # 取一个冻结数据较多的车种+品番+EO
        row = SubList.query.filter(SubList.deleted == False,
                                   SubList.is_frozen == True).first()
        if not row:
            self.skipTest('当前数据中不存在冻结的历史数据')

        sub_rows = _fetch(SubList, row.VehicleType, row.SubPno, row.EoKsc, include_frozen=True)
        indexed = _index_rows(sub_rows, SUB_KEY_FIELDS, SUB_FIELDS)
        # 键重复会加 #序号 后缀，行数仍必须一致（不丢行）
        self.assertEqual(len(indexed), len(sub_rows))

        use_rows = _fetch(UsageList, row.VehicleType, row.SubPno, row.EoKsc, include_frozen=True)
        use_indexed = _index_rows(use_rows, USE_KEY_FIELDS, USE_FIELDS)
        self.assertEqual(len(use_indexed), len(use_rows))

    def test_export_workbook_structure(self):
        """导出：生成 1 张汇总 + 6 张明细表，且表头包含匹配键。"""
        import io
        from openpyxl import load_workbook
        from models.sub_list import SubList
        from routes_eo_compare import (_fill_sheet, _headers, _iter_diff_rows,
                                       _summary_rows, DIFF_TYPES, SUB_FIELDS, USE_FIELDS)

        row = SubList.query.filter(SubList.deleted == False, SubList.is_frozen == False,
                                   SubList.VehicleType.isnot(None)).first()
        self.assertIsNotNone(row)
        results = [_compare_stub(row)]

        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.title = '汇总'
        _fill_sheet(ws, ['品番', '基准EO', '对比EO', '结论'], _summary_rows(results))
        for diff_type, (label, _c) in DIFF_TYPES.items():
            with_change = diff_type == 'modified'
            _fill_sheet(wb.create_sheet(f'SubList-{label}'),
                        _headers(SUB_FIELDS, with_change),
                        _iter_diff_rows(results, 'sublist', SUB_FIELDS, diff_type), diff_type)
            _fill_sheet(wb.create_sheet(f'UsageList-{label}'),
                        _headers(USE_FIELDS, with_change),
                        _iter_diff_rows(results, 'usagelist', USE_FIELDS, diff_type), diff_type)

        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        reloaded = load_workbook(buf)
        self.assertEqual(len(reloaded.sheetnames), 7)
        self.assertIn('SubList-修改', reloaded.sheetnames)
        header = [c.value for c in reloaded['SubList-修改'][1]]
        self.assertIn('回路号', header)
        self.assertIn('变更字段', header)
        # 变更字段/基准值/对比值应紧跟在 品番/基准EO/对比EO 之后，而不是排在最后
        self.assertEqual(header[:6], ['品番', '基准EO', '对比EO',
                                      '变更字段', '基准值', '对比值'])
        data_row = [c.value for c in reloaded['SubList-修改'][2]]
        self.assertEqual(data_row[3], '套线编码')
        self.assertEqual(data_row[4], 'A')
        self.assertEqual(data_row[5], 'B')
        # 新增/删除表不含变更三列
        added_header = [c.value for c in reloaded['SubList-新增'][1]]
        self.assertNotIn('变更字段', added_header)
        self.assertEqual(added_header[:3], ['品番', '基准EO', '对比EO'])


def _compare_stub(row):
    """构造一条最小对比结果，用于验证导出结构。"""
    empty = {'added': [], 'removed': [], 'modified': [],
             'rows': {'base': 1, 'compare': 1},
             'summary': {'added': 0, 'removed': 0, 'modified': 0}}
    return {'part': row.SubPno, 'base_eo': row.EoKsc, 'compare_eo': row.EoKsc,
            'sublist': dict(empty, modified=[{
                'key': row.Circuit or 'K1',
                'values': {'Circuit': row.Circuit or 'K1'},
                'changes': [{'field': 'SetCode', 'label': '套线编码',
                             'base': 'A', 'compare': 'B'}]}]),
            'usagelist': empty}


if __name__ == '__main__':
    unittest.main(verbosity=2)
