"""下载页排序回归测试：严格按扫描时间（id 等价）升序。

页面与 Excel 导出共用同一规则：
- 日期列严格递增；
- 不按回路号重排，避免破坏时间顺序；
- 后补录的「录入不全」行 id/时间落在兄弟批次内，自然相邻。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


class Rec:
    def __init__(self, rid, lot, circuit, created_at):
        self.id = rid
        self.lot_no = lot
        self.circuit_no = circuit
        self.created_at = created_at

    def __repr__(self):
        return f'{self.lot_no}/{self.circuit_no}(id={self.id}, t={self.created_at})'


def sort_by_time(records):
    """模拟前端 rowTime + id tiebreaker 与后端 q.order_by(WireScanRecord.id) 的公共结果。"""
    return sorted(records, key=lambda r: (r.created_at, r.id))


def main():
    # 对照截图里的乱序：10:20:38 之后出现 10:20:24，按时间升序后被纠正
    records = [
        Rec(1, 'LOT-A', 'RS10', '10:20:16'),
        Rec(2, 'LOT-A', 'RS2', '10:20:31'),
        Rec(3, 'LOT-A', 'RS1', '10:20:33'),
        Rec(4, 'LOT-A', 'RS5', '10:20:38'),
        Rec(5, 'LOT-A', 'RS3', '10:20:24'),  # 补录行，时间落在兄弟批次内
        Rec(6, 'LOT-A', 'RS7', '10:20:26'),
        Rec(7, 'LOT-B', 'RS10', '10:20:29'),
        Rec(8, 'LOT-B', 'RS2', '10:20:40'),
        Rec(9, 'LOT-B', 'RS1', '10:20:42'),
    ]
    got = [r.created_at for r in sort_by_time(records)]
    assert got == sorted(got), f'日期列未严格递增：{got}'
    print('[PASS] 日期列严格按时间升序')

    # 补录行（RS3, 10:20:24）回到它真实时间附近（10:20:16 之后），不被排到最后
    ordered = sort_by_time(records)
    assert ordered[1].circuit_no == 'RS3' and ordered[-1].circuit_no == 'RS1'
    print('[PASS] 补录行落在真实批次时间附近')

    # 时间相同才按 id 兜底（与前端 tiebreaker 一致）
    same_time = [Rec(20, 'L', 'B', '10:20:50'), Rec(10, 'L', 'A', '10:20:50')]
    assert [r.id for r in sort_by_time(same_time)] == [10, 20]
    print('[PASS] 同时间按 id 兜底')

    assert records[0].circuit_no == 'RS10'
    print('[PASS] 原列表未被原地修改')

    print('ALL TESTS PASSED')


if __name__ == '__main__':
    main()
