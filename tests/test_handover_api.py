import pytest

from venuegate.entry import app
from venuegate.pipeline import open_fixture
from venuegate.shift_handover import REGISTRY


ROUTE = '/api/venuegate'


@pytest.fixture(autouse=True)
def clean_registry():
    REGISTRY.reset()
    yield
    REGISTRY.reset()


def _sealed_payload(client):
    document = open_fixture()
    late = [('VG-1267', 180.0, 97), ('VG-1266', 200.0, 97), ('VG-1254', 210.0, 97),
            ('VG-1256', 210.0, 97), ('VG-1262', 210.0, 97), ('VG-RECHECK', 210.0, 97),
            ('VG-1259', 200.0, 97), ('VG-1255', 190.0, 97), ('VG-1257', 150.0, 97),
            ('VG-1265', 150.0, 97)]
    payload = client.post(ROUTE + '/run', json={**document, 'late_actuals': [
        {'key': key, 'outcome': outcome, 'result_day': day} for key, outcome, day in late]}).get_json()
    return payload


def test_overview_carries_handover_book():
    payload = app.test_client().get(ROUTE + '/overview').get_json()
    handover = payload['handover']
    assert handover['book_id'].startswith('HB-')
    assert handover['sealing'] == 'WAIT_FOR_MATURITY' and handover['signable'] is False
    assert len(payload['sections']) == 9


def test_late_actuals_accepted_and_change_revision_not_book():
    client = app.test_client()
    document = open_fixture()
    base = client.post(ROUTE + '/run', json=document).get_json()
    revised = client.post(ROUTE + '/run', json={**document, 'late_actuals': [
        {'key': 'VG-1267', 'outcome': 180, 'result_day': 97}]}).get_json()
    assert revised['handover']['book_id'] == base['handover']['book_id']
    assert revised['handover']['revision'] == 2
    assert revised['run_id'] == base['run_id']


def test_signoff_endpoint_seals_and_is_queryable():
    client = app.test_client()
    payload = _sealed_payload(client)
    handover = payload['handover']
    response = client.post(ROUTE + '/handover/sign', json={
        'book_id': handover['book_id'], 'content_digest': handover['content_digest'],
        'signer': '王值班', 'signable': True})
    assert response.status_code == 200
    record = response.get_json()
    assert record['signer'] == '王值班' and record['marker']
    status = client.get(ROUTE + '/handover/' + handover['book_id'])
    assert status.status_code == 200 and status.get_json()['book_id'] == handover['book_id']


def test_signoff_refuses_unsealed_book():
    client = app.test_client()
    handover = client.get(ROUTE + '/overview').get_json()['handover']
    response = client.post(ROUTE + '/handover/sign', json={
        'book_id': handover['book_id'], 'content_digest': handover['content_digest'],
        'signer': '王值班', 'signable': False})
    assert response.status_code == 422 and response.get_json()['code'] == 'SIGNOFF_REJECTED'


def test_signoff_rejects_stale_digest():
    client = app.test_client()
    handover = _sealed_payload(client)['handover']
    response = client.post(ROUTE + '/handover/sign', json={
        'book_id': handover['book_id'], 'content_digest': '0' * 16,
        'signer': '王值班', 'signable': True})
    # 首次登记可写入；同 book_id 再用不同摘要即被拒
    assert response.status_code == 200
    stale = client.post(ROUTE + '/handover/sign', json={
        'book_id': handover['book_id'], 'content_digest': 'f' * 16,
        'signer': '李值班', 'signable': True})
    assert stale.status_code == 422


def test_invalid_late_actuals_rejected():
    client = app.test_client()
    document = open_fixture()
    response = client.post(ROUTE + '/run', json={**document, 'late_actuals': [{'key': 'VG-1267'}]})
    assert response.status_code == 422 and response.get_json()['code'] == 'INVALID_BATCH'
    response = client.post(ROUTE + '/run', json={**document, 'late_actuals': 'nope'})
    assert response.status_code == 422


def test_unknown_book_returns_404():
    response = app.test_client().get(ROUTE + '/handover/HB-unknown')
    assert response.status_code == 404 and response.get_json()['code'] == 'UNKNOWN_BOOK'
