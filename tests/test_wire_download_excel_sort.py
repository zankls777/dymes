"""Excel 导出排序回归测试：导出顺序与下载页面展示顺序一致。

验证 _wire_sort_records_by_lot_circuit 的排序规则：
- 组间：按每个 LOT 的最小 id（扫描批次先后）
- 组内：回路号自然排序（RS1 < RS2 < RS10），让同图纸兄弟回路聚合
- 后补录的「录入不全」行 id 较大但回路号小，应回到兄弟回路中间，不被排到最后
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from routes import _wire_sort_records_by_lot_circuit, _wire_natural_compare


class Rec:
    def __init__(self, rid, lot, circuit):
        self.id = rid
        self.lot_no = lot
        self.circuit_no = circuit

    def __repr__(self):
        return f'{self.lot_no}/{self.circuit_no}(id={self.id})'


def main():
    # 自然比较：数字段按数值
    assert _wire_natural_compare('RS2', 'RS10') < 0
    assert _wire_natural_compare('RS10', 'RS2') > 0
    assert _wire_natural_compare('RS1', 'RS1') == 0
    assert _wire_natural_compare('RS2A', 'RS2B') < 0
    print('[PASS] 自然比较 RS1<RS2<RS10')

    # 场景：两个 LOT，LOT-A 先扫描（id 小），后补录的 RS1（id=100）本应在 RS10 之前
    records = [
        Rec(1, 'LOT-A', 'RS10'),   # 第一批扫描
        Rec(2, 'LOT-A', 'RS2'),
        Rec(100, 'LOT-A', 'RS1'),  # 后补录的「录入不全」兄弟回路，id 最大
        Rec(3, 'LOT-B', 'RS5'),    # 第二批扫描（id 比 LOT-A 首条大）
        Rec(4, 'LOT-B', 'RS1'),
        Rec(101, 'LOT-B', 'RS10'),  # 后补录
    ]
    sorted_records = _wire_sort_records_by_lot_circuit(records)
    got = [(r.lot_no, r.circuit_no) for r in sorted_records]

    expected = [
        ('LOT-A', 'RS1'), ('LOT-A', 'RS2'), ('LOT-A', 'RS10'),  # 兄弟回路聚合
        ('LOT-B', 'RS1'), ('LOT-B', 'RS5'), ('LOT-B', 'RS10'),
    ]
    assert got == expected, f'排序不符：\n实际 {got}\n预期 {expected}'
    print('[PASS] 兄弟回路聚合并按自然序排列，后补录行未落底')

    # LOT 组序按最小 id：LOT-A(1) 在 LOT-B(3) 前
    assert got[0][0] == 'LOT-A' and got[3][0] == 'LOT-B'
    print('[PASS] LOT 组间按扫描批次先后')

    # 输入不被修改
    assert records[0].circuit_no == 'RS10'
    print('[PASS] 原列表未被原地修改')

    print('ALL TESTS PASSED')


if __name__ == '__main__':
    main()
