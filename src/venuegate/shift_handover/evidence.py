from threading import Lock

from .contracts import CLEARED_LATE, RULE_HOLD, SEAL_ON_TIME, HandoverBook
from .service import stable_digest


class SignoffRegistry:
    """清册签收登记。重跑同一班只登记同一 book_id；未达可签收状态拒绝签收。"""

    def __init__(self):
        self._lock = Lock()
        self._books = {}

    def sign_digest(self, book_id, content_digest, *, signer):
        """工作台回传清册摘要时的签收，摘要必须与同班次已登记版次一致。"""
        if not isinstance(book_id, str) or not book_id.startswith('HB-'):
            raise ValueError('清册标识无效')
        if not isinstance(content_digest, str) or len(content_digest) != 16:
            raise ValueError('清册摘要无效')
        if not isinstance(signer, str) or not signer.strip() or len(signer) > 64:
            raise ValueError('签收人无效')
        marker = stable_digest((book_id, content_digest, signer.strip()))[:12]
        with self._lock:
            stored = self._books.get(book_id)
            if stored and stored['content_digest'] != content_digest:
                raise ValueError('同一班次清册已按更早版次签收，迟到实绩须在下一班入账')
            record = {'book_id': book_id, 'content_digest': content_digest,
                      'signer': signer.strip(), 'marker': marker,
                      'revision': stored['revision'] if stored else 1}
            self._books[book_id] = record
            return dict(record)

    def sign(self, book: HandoverBook, *, signer: str):
        if not book.signable or book.sealing != SEAL_ON_TIME:
            raise ValueError('清册仍在等待实绩补齐，不能签收')
        return self.sign_digest(book.book_id, book.content_digest, signer=signer)

    def lookup(self, book_id):
        with self._lock:
            stored = self._books.get(book_id)
            return dict(stored) if stored else None

    def reset(self):
        with self._lock:
            self._books.clear()


REGISTRY = SignoffRegistry()


def handover_evidence(book: HandoverBook):
    tally = book.tally
    shortfall = max(0, tally.carry_demand - tally.shift_capacity)
    head = [
        {'核对项': '清册编号', '数量': book.book_id},
        {'核对项': '版次', '数量': book.revision},
        {'核对项': '封存裁决', '数量': book.sealing},
        {'核对项': '可否签收', '数量': '可签收' if book.signable else '待实绩补齐/工位裁决'},
        {'核对项': '关联当班凭证', '数量': book.run_id},
        {'核对项': '本班已用工位', '数量': tally.current_used},
        {'核对项': '交接前可用工位', '数量': tally.current_balance},
        {'核对项': '承接单数', '数量': tally.carry_orders},
        {'核对项': '承接占用工位', '数量': tally.carry_demand},
        {'核对项': '承接工位缺口', '数量': shortfall},
        {'核对项': '现场补证单数（不占工位）', '数量': tally.rule_hold_orders},
        {'核对项': '迟到实绩核清单数', '数量': tally.cleared_orders},
        {'核对项': '等待实绩成熟单数', '数量': tally.waiting_orders},
        {'核对项': '下一班可用工位', '数量': tally.next_available},
    ]
    return head


def carry_rows(book: HandoverBook):
    verdict_label = {RULE_HOLD: '现场补证', 'WAIT_MATURITY': '待实绩承接', 'TAKE_OVER': '下一班承接',
                     CLEARED_LATE: '迟到核清'}
    return [{'单号': order.key, '作业区': order.cohort, '原处置': order.state, '裁决': verdict_label[order.verdict],
             '预测区间': order.interval, '当班特征': order.drivers, '承接工位': order.reserved_seats,
             '迟到实绩': order.late_outcome if order.late_outcome is not None else '—',
             '转人工原因': order.transfer_reason, '承接依据': order.basis}
            for order in book.orders]


def seat_rows(book: HandoverBook):
    return [{'作业区': delta.cohort, '下一班分区额度': delta.quota,
             '交接前本班可用工位': delta.before_available,
             '承接占用': delta.reserved, '分区缺口': delta.group_shortfall,
             '现场补证单': delta.rule_holds,
             '交接后下一班可用工位': delta.after_available} for delta in book.seat_changes]


def late_rows(book: HandoverBook):
    return [{'单号': item.key, '作业区': item.cohort, '原预测': item.prior_estimate,
             '迟到实绩': item.late_outcome, '原承接工位': item.prior_seats,
             '修订后工位': item.revised_seats, '说明': item.note}
            for item in book.late_adjustments]
