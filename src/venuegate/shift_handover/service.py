from collections import Counter
from hashlib import sha256
from json import dumps
from struct import pack

from .contracts import (CARRY_STATES, CAPACITY_SHORTFALL, CLEARED_LATE, HANDOVER_VERSION, RULE_HOLD,
                        SEAL_ON_TIME, TAKE_OVER, TRANSFER_REASONS, WAIT_FOR_MATURITY, WAIT_MATURITY,
                        CarryOrder, HandoverBook, HandoverTally, LateAdjustment, SeatDelta)


def evidence_bytes(value):
    return dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def stable_digest(items):
    digest = sha256()
    for value in items:
        payload = evidence_bytes(value)
        digest.update(pack('>I', len(payload)))
        digest.update(payload)
    return digest.hexdigest()


def is_mature(record):
    """实绩成熟：已回传有效实绩且非右截尾留架。"""
    return record is not None and record.outcome is not None and record.observed


def hard_rule_active(job):
    """硬规则未解除：暂停单（当前仅 BOOTH_BREAK 为暂停硬规则）。"""
    return job.state == '暂停'


def interval_text(job):
    if job.lower is None:
        return '区间未定义（校准不足）'
    return f'{job.lower:.2f}–{job.upper:.2f}'


def seats_from_outcome(outcome):
    """迟到/成熟实绩核出的承接工位：以实绩人数对照 245 阈值，量测口径不变。"""
    return 1 + int(outcome > 245)


def _basis_text(job, mature, late_outcome, record_outcome):
    if job.state == '暂停':
        return f'硬规则 {job.reason} 未解除，{TRANSFER_REASONS[job.reason]}'
    if mature and late_outcome is not None:
        return f'交班前迟到实绩 {late_outcome:g} 人已核清，原预测 {job.estimate:.2f} 人，不再承接'
    if mature:
        return f'实绩已成熟（{record_outcome:g} 人），按实绩核定承接工位'
    return f'实绩未成熟，按当班预测 {job.estimate:.2f} 人与原处置 {job.state} 承接'


def classify(job, record, late_outcome):
    hard = hard_rule_active(job)
    # 迟到实绩是交班前外部补录的核清依据，与记录本体实绩同等视为成熟
    mature = is_mature(record) or late_outcome is not None
    if hard:
        # 硬规则未解除：即使实绩补到也保留现场补证，不占下一班工位，不等待
        return RULE_HOLD, hard, mature, 0
    if mature and late_outcome is not None:
        # 交班前补到迟到实绩且已核清：本单闭环，不承接
        return CLEARED_LATE, hard, mature, 0
    if mature:
        demand = seats_from_outcome(record.outcome)
        return TAKE_OVER, hard, mature, demand
    # 实绩未成熟的软处置单：可等结果补齐；封存前先按预测承接
    return WAIT_MATURITY, hard, mature, job.cost


def build_handover(*, rows, jobs, records, allocation, policy, shift_day, as_of, receipt,
                   late_actuals=()):
    """生成值班交接清册。纯函数：同入参重跑得到同一份清册（book_id/摘要不变）。

    rows: pipeline.rows_for 产出的展示行（含 drivers/interval/measurements）
    jobs: usher_capacity.Plan.jobs
    records: intake.entries（VenuegateRecord，用于实绩成熟判定）
    allocation: usher_capacity.Plan
    policy: usher_capacity Policy
    receipt: entrance_register BatchReceipt（封账凭证，保持原样引用）
    late_actuals: 交班前补到的迟到实绩 (key, outcome, result_day) 序列
    """
    job_by_key = {job.key: job for job in jobs}
    record_by_key = {record.key: record for record in records}
    late_by_key = {item[0]: item for item in late_actuals}
    if len(late_by_key) != len(late_actuals):
        raise ValueError('迟到实绩单号重复')
    unknown = sorted(set(late_by_key) - set(job_by_key))
    if unknown:
        raise ValueError(f'迟到实绩单号不在当班单据中：{"、".join(unknown)}')
    # 已分派/观察单已闭环，迟到实绩不改变交接结论，仅承接候选单参与裁决
    effective_late = {key: item for key, item in late_by_key.items()
                      if job_by_key[key].state in CARRY_STATES}

    orders = []
    adjustments = []
    carry_demand = 0
    waiting = 0
    rule_holds = 0
    cleared = 0
    reserved_by_group = Counter()
    hold_by_group = Counter()

    for row in rows:
        key = row['key']
        job = job_by_key[key]
        if job.state not in CARRY_STATES:
            continue
        record = record_by_key.get(key)
        late = effective_late.get(key)
        late_outcome = late[1] if late else None
        verdict, hard, mature, reserved = classify(job, record, late_outcome)

        if verdict == RULE_HOLD:
            rule_holds += 1
            hold_by_group[job.cohort] += 1
        elif verdict == CLEARED_LATE:
            cleared += 1
            revised = seats_from_outcome(late_outcome)
            adjustments.append(LateAdjustment(
                key=key, cohort=job.cohort, prior_estimate=job.estimate, late_outcome=late_outcome,
                prior_seats=job.cost, revised_seats=revised,
                note=f'迟到实绩 {late_outcome:g} 人核清，原承接 {job.cost} 工位释放，下一班承接额修订 {job.cost} → 0'))
        elif verdict == TAKE_OVER:
            carry_demand += reserved
            reserved_by_group[job.cohort] += reserved
            if record is not None and record.outcome is not None and reserved != job.cost:
                adjustments.append(LateAdjustment(
                    key=key, cohort=job.cohort, prior_estimate=job.estimate, late_outcome=record.outcome,
                    prior_seats=job.cost, revised_seats=reserved,
                    note=f'成熟实绩 {record.outcome:g} 人替换预测口径，承接工位 {job.cost} → {reserved}'))
        elif verdict == WAIT_MATURITY:
            waiting += 1
            carry_demand += reserved
            reserved_by_group[job.cohort] += reserved

        orders.append(CarryOrder(
            key=key, cohort=job.cohort, state=job.state, reason=job.reason, verdict=verdict,
            hard_rule=hard, mature=mature, estimate=job.estimate, interval=interval_text(job),
            drivers=row['drivers'], reserved_seats=reserved, late_outcome=late_outcome,
            transfer_reason=TRANSFER_REASONS.get(job.reason, job.summary),
            basis=_basis_text(job, mature, late_outcome,
                              record.outcome if record is not None else None)))

    capacity = allocation.capacity
    current_used = capacity - allocation.balance
    next_available = max(0, capacity - carry_demand)

    used_by_group = dict(allocation.used_by_group)
    groups = sorted(set(used_by_group) | set(reserved_by_group) | set(hold_by_group))
    seat_changes = []
    for group in groups:
        # 交接前：本班该作业区剩余额度；交接后：下一班同区额度扣除承接预占
        quota = policy.group_quota
        before = max(0, quota - used_by_group.get(group, 0))
        reserved = reserved_by_group.get(group, 0)
        covered = min(reserved, quota)
        group_shortfall = reserved - covered
        after = quota - covered
        seat_changes.append(SeatDelta(
            cohort=group, quota=quota, before_available=before, reserved=reserved,
            after_available=after, group_shortfall=group_shortfall,
            rule_holds=hold_by_group.get(group, 0)))

    group_shortfall_total = sum(delta.group_shortfall for delta in seat_changes)
    global_shortfall = max(0, carry_demand - capacity)
    shortfall = max(global_shortfall, group_shortfall_total)

    tally = HandoverTally(
        shift_capacity=capacity, current_used=current_used, current_balance=allocation.balance,
        carry_orders=sum(1 for order in orders if order.verdict != CLEARED_LATE),
        carry_demand=carry_demand, rule_hold_orders=rule_holds, cleared_orders=cleared,
        next_available=next_available, waiting_orders=waiting)

    if waiting:
        sealing = WAIT_FOR_MATURITY
    elif shortfall:
        sealing = CAPACITY_SHORTFALL
    else:
        sealing = SEAL_ON_TIME
    seal_basis = [
        f'裁决口径：{HANDOVER_VERSION}',
        f'实绩未成熟且无硬规则的承接单 {waiting} 张' + ('，按时封存条件未满足，等待结果补齐' if waiting else '，实绩状态满足封存条件'),
        f'硬规则未解除单 {rule_holds} 张，保留现场补证要求，不占下一班工位',
        f'迟到实绩核清单 {cleared} 张，已从承接额中释放',
        f'承接占用 {carry_demand} 工位，下一班总额 {capacity} 工位'
        + (f'，缺口 {shortfall} 工位，需扩额或分批后再封存' if shortfall else '，承接量与剩余工位对得上'),
    ]

    late_payload = sorted(effective_late.values())
    late_digest = stable_digest(late_payload)[:16] if late_payload else ''
    identity = stable_digest((shift_day, as_of, receipt.stamp, receipt.policy_hash, capacity,
                              policy.group_quota, HANDOVER_VERSION))[:16]
    order_payload = tuple((order.key, order.verdict, order.reserved_seats, order.mature,
                           order.hard_rule, order.late_outcome) for order in orders)
    content_digest = stable_digest((identity, late_digest, order_payload,
                                    tuple((delta.cohort, delta.before_available, delta.after_available)
                                          for delta in seat_changes)))[:16]
    revision = 1 + (1 if late_payload else 0)

    return HandoverBook(
        book_id=f'HB-{identity}', revision=revision, sealing=sealing, signable=(sealing == SEAL_ON_TIME),
        shift_day=shift_day, as_of=as_of, run_id=receipt.stamp, policy_hash=receipt.policy_hash,
        batch_hash=receipt.batch_hash, tally=tally, orders=tuple(orders),
        seat_changes=tuple(seat_changes), late_adjustments=tuple(adjustments),
        late_digest=late_digest, content_digest=content_digest, seal_basis=tuple(seal_basis))
