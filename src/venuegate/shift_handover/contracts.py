from dataclasses import dataclass, field

HANDOVER_VERSION = 'venuegate.handover.20261126.v1'

# 承接单的现场裁决结论
RULE_HOLD = 'RULE_HOLD'                 # 硬规则未解除：保留现场补证，不占下一班工位
WAIT_MATURITY = 'WAIT_MATURITY'         # 实绩未成熟：可等结果补齐
TAKE_OVER = 'TAKE_OVER'                 # 下一班承接
CLEARED_LATE = 'CLEARED_LATE'           # 交班前迟到实绩已核清，不再承接

# 封存裁决
SEAL_ON_TIME = 'SEAL_ON_TIME'           # 按时封存
WAIT_FOR_MATURITY = 'WAIT_FOR_MATURITY'  # 等结果补齐后封存
CAPACITY_SHORTFALL = 'CAPACITY_SHORTFALL'  # 承接量超过下一班工位，需扩额或分批

# 转人工原因码到可读说明
TRANSFER_REASONS = {
    'AISLE_OCCUPANCY_LIMIT': '现场通道额度不足，转入下一班继续排队',
    'CAPACITY_REACHED': '本班工位额度用尽，转下一班承接',
    'GROUP_CAP_REACHED': '作业区额度封顶，转下一班承接',
    'BAND_UNSUPPORTED': '作业频段不支持，需人工安排',
    'NO_PREOPEN_WINDOW': '到车过早，需核实提前开闸时刻',
    'OUT_OF_REFERENCE': '分布偏移超出参考域，需人工核对原始单据',
    'INSUFFICIENT_CALIBRATION': '校准样本不足，需人工判读',
    'BOOTH_BREAK': '硬规则暂停：备用核验口须先验电，现场补证后解除',
}

CARRY_STATES = frozenset(('候补', '人工判读', '暂停'))


@dataclass(frozen=True, slots=True)
class CarryOrder:
    key: str
    cohort: str
    state: str                      # 原当班处置状态
    reason: str                     # 原原因码
    verdict: str                    # 交接裁决（RULE_HOLD / WAIT_MATURITY / TAKE_OVER / CLEARED_LATE）
    hard_rule: bool                 # 硬规则是否仍未解除
    mature: bool                    # 实绩是否成熟
    estimate: float
    interval: str                   # 当班特征与预测区间展示串
    drivers: str                    # 当班主要影响项
    reserved_seats: int             # 对下一班工位的承接占用（硬规则单为 0）
    late_outcome: float | None      # 交班前补到的迟到实绩
    transfer_reason: str            # 转人工/承接原因（可读）
    basis: str                      # 承接依据说明

    def __post_init__(self):
        if self.hard_rule and self.reserved_seats != 0:
            raise ArithmeticError('硬规则未解除的单不得占用下一班工位')
        if self.verdict == TAKE_OVER and self.reserved_seats <= 0:
            raise ArithmeticError('承接单必须列明承接工位')
        if self.verdict == CLEARED_LATE and self.late_outcome is None:
            raise ValueError('核清单必须带迟到实绩')


@dataclass(frozen=True, slots=True)
class SeatDelta:
    cohort: str
    quota: int                      # 下一班该作业区工位额度
    before_available: int           # 交接前该作业区本班剩余工位
    reserved: int                   # 承接预占工位
    after_available: int            # 交接后下一班该作业区可用工位（不小于 0）
    group_shortfall: int            # 分区承接缺口（超出额度、须扩额/分批的部分）
    rule_holds: int                 # 现场补证（不占工位）单量

    def __post_init__(self):
        for value in (self.quota, self.before_available, self.reserved,
                      self.after_available, self.group_shortfall, self.rule_holds):
            if value < 0:
                raise ArithmeticError('工位余额不能为负')
        # 承接预占 = 额度内承接 + 分区缺口；额度内承接 = 分区额度 - 交接后可用
        if self.reserved != self.quota - self.after_available + self.group_shortfall:
            raise ArithmeticError('工位变化与承接占用对不上')


@dataclass(frozen=True, slots=True)
class LateAdjustment:
    key: str
    cohort: str
    prior_estimate: float
    late_outcome: float
    prior_seats: int
    revised_seats: int
    note: str


@dataclass(frozen=True, slots=True)
class HandoverTally:
    shift_capacity: int             # 下一班工位总额
    current_used: int               # 本班已用工位
    current_balance: int            # 本班结余工位（交接前本班口径）
    carry_orders: int               # 承接单数
    carry_demand: int               # 承接占用工位合计（对下一班总额预占）
    rule_hold_orders: int           # 硬规则现场补证单数（不占工位）
    cleared_orders: int             # 迟到实绩核清单数
    next_available: int             # 下一班可用工位（承接超额时为 0，缺口进封存裁决）
    waiting_orders: int             # 仍等待实绩成熟的单数

    def __post_init__(self):
        if self.next_available != max(0, self.shift_capacity - self.carry_demand):
            raise ArithmeticError('承接量与下一班剩余工位对不上')
        if self.current_used + self.current_balance != self.shift_capacity:
            raise ArithmeticError('交接前后工位总额不平')
        if self.carry_orders < self.waiting_orders:
            raise ArithmeticError('等待成熟单数不能超过承接单数')


@dataclass(frozen=True, slots=True)
class HandoverBook:
    book_id: str                    # 同一班次清册身份（重跑不新增）
    revision: int                   # 迟到实绩补录版次（首版 1）
    sealing: str                    # SEAL_ON_TIME / WAIT_FOR_MATURITY
    signable: bool                  # 是否可签收
    shift_day: int
    as_of: int
    run_id: str                     # 关联的当班封账凭证（保持原样）
    policy_hash: str
    batch_hash: str
    tally: HandoverTally
    orders: tuple[CarryOrder, ...]
    seat_changes: tuple[SeatDelta, ...]
    late_adjustments: tuple[LateAdjustment, ...]
    late_digest: str                # 迟到实绩内容摘要（无迟到时为固定空串）
    content_digest: str
    seal_basis: tuple[str, ...]     # 封存裁决依据
    signed: bool = False
    signoff: dict = field(default_factory=dict)
