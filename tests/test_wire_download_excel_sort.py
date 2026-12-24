"""下载页/导出排序回归测试：按 LOT + SetCode 图纸组聚合。

页面与 Excel 导出共用 _wire_sort_records_by_drawing：
- LOT 组间按该批最小 id（扫描批次先后）；
- LOT 内按 SetCode 图纸分组，组内按回路号自然序（RS2 < RS10）；
- 后补录的「录入不全」行回到所属图纸组，不被排到末尾；
- 快照缺 SetCode 的回路回退「无图纸编号」组（同 LOT 内仍连续聚合）。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

os.environ['FLASK_CONFIG'] = 'testing'
os.environ['ADMIN_PASSWORD'] = 'wire-drawing-sort-test'

from routes import _wire_natural_compare, _wire_sort_records_by_drawing  # noqa: E402


class Rec:
    def __init__(self, rid, lot, circuit):
        self.id = rid
        self.lot_no = lot
        self.circuit_no = circuit

    def __repr__(self):
        return f'{self.lot_no}/{self.circuit_no}(id={self.id})'


def main():
    assert _wire_natural_compare('RS2', 'RS10') < 0
    assert _wire_natural_compare('RS10', 'RS2') > 0
    print('[PASS] 自然比较 RS2 < RS10')

    # 对照截图：LOT-A 两张图纸，后补录的 RS1(id=100) 与 RS3(id=101) 属于图纸 G1/G2
    records = [
        Rec(1, 'LOT-A', 'RS10'),    # G1
        Rec(2, 'LOT-A', 'RS2'),     # G1
        Rec(100, 'LOT-A', 'RS1'),   # G1 补录行（录入不全）
        Rec(3, 'LOT-B', 'RS5'),     # G3
        Rec(4, 'LOT-B', 'RS1'),     # G3
        Rec(101, 'LOT-A', 'RS3'),   # G2 补录行（录入不全）
        Rec(5, 'LOT-B', 'RS10'),    # G3 补录行
        Rec(6, 'LOT-A', 'RS4'),     # G2
    ]
    drawing_map = {
        'LOT-A': {'RS10': 'G1', 'RS2': 'G1', 'RS1': 'G1',
                  'RS3': 'G2', 'RS4': 'G2'},
        'LOT-B': {'RS5': 'G3', 'RS1': 'G3', 'RS10': 'G3'},
    }
    got = [(r.lot_no, r.circuit_no) for r in
           _wire_sort_records_by_drawing(records, drawing_map)]
    expected = [
        ('LOT-A', 'RS1'), ('LOT-A', 'RS2'), ('LOT-A', 'RS10'),  # G1 兄弟回路聚合
        ('LOT-A', 'RS3'), ('LOT-A', 'RS4'),                     # G2 兄弟回路聚合
        ('LOT-B', 'RS1'), ('LOT-B', 'RS5'), ('LOT-B', 'RS10'),  # G3 兄弟回路聚合
    ]
    assert got == expected, f'排序不符：\n实际 {got}\n预期 {expected}'
    print('[PASS] 同 LOT 同图纸兄弟回路聚合，补录行回到所属图纸组')

    # 快照缺 SetCode 时：同 LOT 的行连续，缺失组排在已知图纸组之后
    no_code = [Rec(1, 'LOT-A', 'RS5'), Rec(2, 'LOT-A', 'RS1'), Rec(3, 'LOT-A', 'RS9')]
    got2 = [(r.lot_no, r.circuit_no) for r in
            _wire_sort_records_by_drawing(no_code, {'LOT-A': {'RS1': 'G1'}})]
    assert got2 == [('LOT-A', 'RS1'), ('LOT-A', 'RS5'), ('LOT-A', 'RS9')], got2
    print('[PASS] 缺 SetCode 回退同 LOT 连续聚合')

    assert records[0].circuit_no == 'RS10'
    print('[PASS] 原列表未被原地修改')

    print('ALL TESTS PASSED')


if __name__ == '__main__':
    main()
