import pytest

from venuegate.pipeline import execute, open_fixture
from venuegate.shift_handover import REGISTRY, SignoffRegistry, carry_rows, handover_evidence, seat_rows
from venuegate.shift_handover.contracts import (CAPACITY_SHORTFALL, CLEARED_LATE, RULE_HOLD, SEAL_ON_TIME,
                                                TAKE_OVER, WAIT_FOR_MATURITY, WAIT_MATURITY,
                                                CarryOrder, HandoverTally, SeatDelta)


@pytest.fixture
def document():
    return open_fixture()


@pytest.fixture(autouse=True)
def clean_registry():
    REGISTRY.reset()
    yield
    REGISTRY.reset()


def test_default_shift_book_lists_all_unresolved_orders(document):
    report = execute(document['records'], as_of=document['as_of'])
    handover = report['handover']
    verdicts = {order['key']: order['verdict'] for order in handover['orders']}
    # 9 候补 + 1 人工判读 = 10 张待实绩承接；1 张硬规则暂停保留现场补证
    assert handover['tally']['waiting_orders'] == 10
    assert handover['tally']['rule_hold_orders'] == 1
    assert verdicts['VG-1258'] == RULE_HOLD
    assert all(verdict == WAIT_MATURITY for key, verdict in verdicts.items() if key != 'VG-1258')
    # 清册环节挂在第 9 节并带封存依据
    section = report['sections'][8]
    assert section['key'] == 'shift_handover'
    assert any('封存依据' in row for row in section['records'])


def test_hard_rule_holds_keep_field_evidence_and_never_consume_seats(document):
    report = execute(document['records'], as_of=document['as_of'])
    hard = next(order for order in report['handover']['orders'] if order['key'] == 'VG-1258')
    assert hard['hard_rule'] is True and hard['reserved_seats'] == 0
    assert hard['reason'] == 'BOOTH_BREAK'
    assert '验电' in hard['transfer_reason'] and '现场补证' in hard['basis']
    # 即使交班前补到迟到实绩，硬规则未解除仍不占工位
    late = [('VG-1258', 305.0, 97)]
    revised = execute(document['records'], as_of=document['as_of'], late_actuals=late)
    hard = next(order for order in revised['handover']['orders'] if order['key'] == 'VG-1258')
    assert hard['verdict'] == RULE_HOLD and hard['reserved_seats'] == 0


def test_rerun_same_shift_never_creates_new_book(document):
    first = execute(document['records'], as_of=document['as_of'])
    second = execute(list(reversed(document['records'])), as_of=document['as_of'])
    assert first['handover']['book_id'] == second['handover']['book_id']
    assert first['handover']['content_digest'] == second['handover']['content_digest']
    assert first['run_id'] == second['run_id']  # 当班凭证保持原样


def test_late_actuals_revise_carry_amount_but_keep_book_identity(document):
    late = [('VG-1267', 180.0, 97)]  # 预测 293（2 工位）→ 实绩 180（1 工位阈值下核清释放）
    base = execute(document['records'], as_of=document['as_of'])
    revised = execute(document['records'], as_of=document['as_of'], late_actuals=late)
    assert revised['handover']['book_id'] == base['handover']['book_id']
    assert revised['handover']['revision'] == 2 and base['handover']['revision'] == 1
    assert revised['handover']['late_digest']
    cleared = next(order for order in revised['handover']['orders'] if order['key'] == 'VG-1267')
    assert cleared['verdict'] == CLEARED_LATE and cleared['reserved_seats'] == 0
    assert revised['handover']['tally']['cleared_orders'] == 1
    adjustment = revised['handover']['late_adjustments'][0]
    assert adjustment['key'] == 'VG-1267' and adjustment['prior_seats'] == 2
    # 承接额随迟到实绩下降，剩余工位对应回升
    assert revised['handover']['tally']['carry_demand'] == base['handover']['tally']['carry_demand'] - 2
    # 当班封账凭证不因迟到实绩改口径（run_id 不变）
    assert revised['run_id'] == base['run_id']


def test_sealing_waits_when_actuals_immature_and_seals_on_time_when_cleared(document):
    waiting = execute(document['records'], as_of=document['as_of'])
    assert waiting['handover']['sealing'] == WAIT_FOR_MATURITY
    assert waiting['handover']['signable'] is False
    late = [('VG-1267', 180.0, 97), ('VG-1266', 200.0, 97), ('VG-1254', 210.0, 97),
            ('VG-1256', 210.0, 97), ('VG-1262', 210.0, 97), ('VG-RECHECK', 210.0, 97),
            ('VG-1259', 200.0, 97), ('VG-1255', 190.0, 97), ('VG-1257', 150.0, 97),
            ('VG-1265', 150.0, 97)]
    sealed = execute(document['records'], as_of=document['as_of'], late_actuals=late)
    # 硬规则单不阻塞按时封存；其余单全部核清后可签收
    assert sealed['handover']['sealing'] == SEAL_ON_TIME
    assert sealed['handover']['signable'] is True
    assert sealed['handover']['tally']['waiting_orders'] == 0


def test_capacity_shortfall_is_ruled_not_crashed(document):
    # 小额度班次：承接需求超过下一班总额时显式裁决
    tight = execute(document['records'], capacity=1, as_of=document['as_of'])
    handover = tight['handover']
    assert handover['sealing'] in {CAPACITY_SHORTFALL, WAIT_FOR_MATURITY}
    tally = handover['tally']
    assert tally['next_available'] == max(0, tally['shift_capacity'] - tally['carry_demand'])
    assert any(delta['group_shortfall'] >= 0 for delta in handover['seat_changes'])


def test_tally_conserves_seats_and_matches_remaining_positions(document):
    report = execute(document['records'], capacity=20, as_of=document['as_of'])
    tally = report['handover']['tally']
    assert tally['shift_capacity'] == tally['carry_demand'] + max(0, tally['shift_capacity'] - tally['carry_demand'])
    assert tally['current_used'] + tally['current_balance'] == tally['shift_capacity']
    assert tally['next_available'] == max(0, tally['shift_capacity'] - tally['carry_demand'])
    # 分区工位变化逐区守恒：承接 = 额度内占用 + 缺口
    for delta in report['handover']['seat_changes']:
        covered = delta['quota'] - delta['after_available']
        assert delta['reserved'] == covered + delta['group_shortfall']


def test_signoff_requires_sealable_book_and_is_idempotent(document):
    waiting = execute(document['records'], as_of=document['as_of'])
    registry = SignoffRegistry()
    # 未达可签收状态：对象级 sign() 拒绝
    with pytest.raises(ValueError, match='不能签收'):
        registry.sign(_book(waiting), signer='张值班')
    late = [('VG-1267', 180.0, 97), ('VG-1266', 200.0, 97), ('VG-1254', 210.0, 97),
            ('VG-1256', 210.0, 97), ('VG-1262', 210.0, 97), ('VG-RECHECK', 210.0, 97),
            ('VG-1259', 200.0, 97), ('VG-1255', 190.0, 97), ('VG-1257', 150.0, 97),
            ('VG-1265', 150.0, 97)]
    sealed = execute(document['records'], as_of=document['as_of'], late_actuals=late)
    payload = sealed['handover']
    first = registry.sign_digest(payload['book_id'], payload['content_digest'], signer='张值班')
    second = registry.sign_digest(payload['book_id'], payload['content_digest'], signer='张值班')
    assert first == second
    assert registry.lookup(payload['book_id'])['signer'] == '张值班'
    with pytest.raises(ValueError, match='更早版次'):
        registry.sign_digest(payload['book_id'], '0' * 16, signer='李值班')
    # 可签收清册对象级签收同样幂等
    assert registry.sign(_book(sealed), signer='张值班')['marker'] == first['marker']


def test_evidence_rows_expose_basis_and_seat_movement(document):
    full = execute(document['records'], as_of=document['as_of'])
    book = _book(full)
    carries = carry_rows(book)
    assert carries and all(row['承接依据'] and row['转人工原因'] for row in carries)
    seats = seat_rows(book)
    assert seats and all('交接后下一班可用工位' in row for row in seats)
    head = handover_evidence(book)
    assert any(row['核对项'] == '下一班可用工位' for row in head)


def test_carry_order_rejects_hard_rule_consuming_seats():
    with pytest.raises(ArithmeticError, match='硬规则'):
        CarryOrder(key='X', cohort='甲区', state='暂停', reason='BOOTH_BREAK', verdict=RULE_HOLD,
                   hard_rule=True, mature=False, estimate=100.0, interval='–', drivers='',
                   reserved_seats=1, late_outcome=None, transfer_reason='x', basis='y')
    with pytest.raises(ArithmeticError, match='承接工位'):
        CarryOrder(key='Y', cohort='甲区', state='候补', reason='CAPACITY_REACHED', verdict=TAKE_OVER,
                   hard_rule=False, mature=False, estimate=100.0, interval='–', drivers='',
                   reserved_seats=0, late_outcome=None, transfer_reason='x', basis='y')


def test_tally_rejects_unbalanced_seats():
    with pytest.raises(ArithmeticError, match='剩余工位'):
        HandoverTally(shift_capacity=10, current_used=6, current_balance=4, carry_orders=2,
                      carry_demand=5, rule_hold_orders=0, cleared_orders=0,
                      next_available=7, waiting_orders=0)


def test_seat_delta_rejects_broken_conservation():
    with pytest.raises(ArithmeticError, match='承接占用'):
        SeatDelta(cohort='甲区', quota=8, before_available=6, reserved=3,
                  after_available=2, group_shortfall=1, rule_holds=0)


def test_unknown_late_actual_key_rejected(document):
    with pytest.raises(ValueError, match='不在当班单据'):
        execute(document['records'], as_of=document['as_of'],
                late_actuals=[('VG-NOPE', 100.0, 97)])


def test_late_actual_on_closed_order_does_not_revise_book(document):
    # VG-1263 为已分派单，其迟到实绩不影响交接，版次保持 1
    base = execute(document['records'], as_of=document['as_of'])
    revised = execute(document['records'], as_of=document['as_of'],
                      late_actuals=[('VG-1263', 120.0, 97)])
    assert revised['handover']['book_id'] == base['handover']['book_id']
    assert revised['handover']['revision'] == 1
    assert revised['handover']['late_digest'] == ''
    assert revised['handover']['content_digest'] == base['handover']['content_digest']


def test_duplicate_late_actual_key_rejected(document):
    with pytest.raises(ValueError, match='重复'):
        execute(document['records'], as_of=document['as_of'],
                late_actuals=[('VG-1267', 180.0, 97), ('VG-1267', 190.0, 98)])


def test_mature_record_uses_outcome_based_seats(document):
    # 在原始单据中给候补单补成熟实绩（received <= as_of），走 TAKE_OVER 实绩口径
    records = [dict(row) for row in document['records']]
    target = next(row for row in records if row['key'] == 'VG-1257')
    target['outcome'] = 300
    target['result_day'] = 95
    report = execute(records, as_of=document['as_of'])
    order = next(item for item in report['handover']['orders'] if item['key'] == 'VG-1257')
    assert order['verdict'] == TAKE_OVER and order['mature'] is True
    assert order['reserved_seats'] == 2  # 300 > 245


# --- helpers -------------------------------------------------------------

def _book(report):
    from venuegate.shift_handover.contracts import HandoverBook
    data = report['handover']
    return HandoverBook(
        book_id=data['book_id'], revision=data['revision'], sealing=data['sealing'],
        signable=data['signable'], shift_day=96, as_of=96, run_id=data['run_id'],
        policy_hash='', batch_hash='', tally=_tally(data['tally']),
        orders=tuple(_order(item) for item in data['orders']),
        seat_changes=tuple(_delta(item) for item in data['seat_changes']),
        late_adjustments=(), late_digest=data['late_digest'],
        content_digest=data['content_digest'], seal_basis=tuple(data['seal_basis']))


def _tally(data):
    return HandoverTally(**data)


def _order(item):
    return CarryOrder(**item)


def _delta(item):
    return SeatDelta(**item)
