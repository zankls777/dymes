from db import db
from utils.time_utils import get_utc8_time, format_utc8_time


class WireScanDraft(db.Model):
    """补线打端子 - 扫描录入待保存清单草稿

    用途：扫描录入页「待保存清单」原先仅存浏览器 localStorage（2 小时有效），
    换设备/换浏览器后丢失。改为按用户落库临时保存，登录任意设备均可恢复继续编辑。

    规则：
        1. 每个用户仅一条草稿（user_id 唯一），整份 JSON 覆盖式更新；
        2. 有效期 2 小时（滑动续期：每次写入刷新 expires_at = now + 2h）；
        3. 读取时若已过期则惰性删除并返回空清单；
        4. 正式保存成功或「一键清除」后删除草稿。
    """
    __tablename__ = 'wire_scan_draft'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user_info.id'),
                        nullable=False, unique=True, comment='草稿归属用户')
    # 草稿内容 JSON 文本：{"items": [{tmpId, lot_no, circuit_no, machine_no, wire_qty, scan_at, created_by_name}]}
    payload = db.Column(db.Text, nullable=False, default='{"items": []}', comment='草稿清单JSON')
    item_count = db.Column(db.Integer, default=0, comment='清单条数（冗余统计）')
    created_at = db.Column(db.DateTime, default=get_utc8_time, comment='首次创建时间（UTC+8）')
    updated_at = db.Column(db.DateTime, default=get_utc8_time, onupdate=get_utc8_time,
                           comment='最后写入时间（UTC+8）')
    expires_at = db.Column(db.DateTime, nullable=True, index=True, comment='过期时间（最后写入+2小时）')

    def to_dict(self):
        """转换为字典（供接口返回）"""
        return {
            'user_id': self.user_id,
            'payload': self.payload,
            'item_count': self.item_count or 0,
            'created_at': format_utc8_time(self.created_at) if self.created_at else None,
            'updated_at': format_utc8_time(self.updated_at) if self.updated_at else None,
            'expires_at': format_utc8_time(self.expires_at) if self.expires_at else None,
        }
