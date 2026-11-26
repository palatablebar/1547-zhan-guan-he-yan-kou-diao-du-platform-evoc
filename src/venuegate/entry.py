from argparse import ArgumentParser
from functools import lru_cache
import json
from pathlib import Path
import re

from flask import Flask, jsonify, render_template, request
from werkzeug.exceptions import BadRequest, RequestEntityTooLarge, UnsupportedMediaType

from .pipeline import DISPLAY, MODULES, execute, open_fixture, preview
from .shift_handover import REGISTRY

app = Flask(__name__, static_folder='web/static', template_folder='web/templates')
app.config['MAX_CONTENT_LENGTH'] = 1_500_000
app.json.sort_keys = False


def validate_parameters(capacity, strategy):
    if type(capacity) is not int or not 1 <= capacity <= 60:
        raise ValueError('额度应是 1 到 60 的整数')
    if not isinstance(strategy, str) or strategy not in {'balanced', 'focus'}:
        raise ValueError('策略应是 balanced 或 focus')
    return capacity, strategy


def validate_late_actuals(posted):
    items = posted.get('late_actuals', ())
    if not isinstance(items, (list, tuple)):
        raise ValueError('迟到实绩须为数组')
    if len(items) > 2500:
        raise ValueError('迟到实绩最多 2500 条')
    normalized = []
    seen = set()
    for item in items:
        if not isinstance(item, dict) or set(item) - {'key', 'outcome', 'result_day'}:
            raise ValueError('迟到实绩字段无效，仅接受 key/outcome/result_day')
        key, outcome, result_day = item.get('key'), item.get('outcome'), item.get('result_day')
        if type(key) is not str or not key.strip() or type(outcome) not in (int, float) or isinstance(outcome, bool) \
                or not 0 <= outcome <= 10000 or type(result_day) is not int:
            raise ValueError('迟到实绩取值无效')
        if key in seen:
            raise ValueError('迟到实绩单号重复')
        seen.add(key)
        normalized.append((key, float(outcome), result_day))
    return tuple(normalized)


@lru_cache(maxsize=8)
def sample(capacity=12, strategy='balanced'):
    return preview(capacity, strategy)


@app.get('/')
def home():
    return render_template('desk.html', modules=MODULES, display=DISPLAY)


@app.get('/health')
def health():
    return {'status': 'ok', 'service': 'venuegate'}


@app.get('/api/venuegate/overview')
def overview():
    return jsonify(sample())


@app.post('/api/venuegate/run')
def run_case():
    try:
        posted = request.get_json()
        if not isinstance(posted, dict) or posted.keys() - {'capacity', 'strategy', 'records', 'as_of', 'late_actuals'}:
            raise ValueError('请求字段无效')
        mode = posted.get('strategy', 'balanced')
        capacity, strategy = validate_parameters(posted.get('capacity', 12), mode)
        late_actuals = validate_late_actuals(posted)
        if 'records' not in posted:
            if 'as_of' in posted:
                raise ValueError('导入截止日需要同时提交 records')
            if late_actuals:
                raise ValueError('迟到实绩需要同时提交 records')
            return jsonify(sample(capacity, strategy))
        as_of = posted.get('as_of', 96)
        if type(as_of) is not int or not 91 <= as_of <= 3650:
            raise ValueError('截止日须在第 91 日后')
        return jsonify(execute(posted['records'], capacity, strategy, as_of=as_of, late_actuals=late_actuals))
    except (BadRequest, UnsupportedMediaType):
        return jsonify(code='INVALID_JSON', message='请提交 JSON 对象'), 400
    except ValueError as issue:
        return jsonify(code='INVALID_BATCH', message=str(issue)), 422


@app.post('/api/venuegate/handover/sign')
def sign_handover():
    try:
        posted = request.get_json()
        if not isinstance(posted, dict) or set(posted) - {'book_id', 'content_digest', 'signer', 'signable'}:
            raise ValueError('请求字段无效')
        if posted.get('signable') is not True:
            raise ValueError('清册仍在等待实绩补齐，不能签收')
        record = REGISTRY.sign_digest(posted.get('book_id'), posted.get('content_digest'),
                                      signer=posted.get('signer'))
    except (BadRequest, UnsupportedMediaType):
        return jsonify(code='INVALID_JSON', message='请提交 JSON 对象'), 400
    except ValueError as issue:
        return jsonify(code='SIGNOFF_REJECTED', message=str(issue)), 422
    return jsonify(record)


@app.get('/api/venuegate/handover/<book_id>')
def handover_status(book_id):
    record = REGISTRY.lookup(book_id)
    if record is None:
        return jsonify(code='UNKNOWN_BOOK', message='未找到交接清册签收记录'), 404
    return jsonify(record)


@app.get('/api/venuegate/stages/<stage>')
def stage_detail(stage):
    mapping = {slug: index for index, (slug, _) in enumerate(MODULES)}
    if stage not in mapping:
        return jsonify(code='UNKNOWN_STAGE', message='未找到业务环节'), 404
    try:
        raw = request.args.get('capacity', '12')
        if not re.fullmatch(r'[0-9]{1,2}', raw):
            raise ValueError('额度应是 1 到 60 的整数')
        capacity, strategy = validate_parameters(int(raw), request.args.get('strategy', 'balanced'))
    except ValueError as issue:
        return jsonify(code='INVALID_BATCH', message=str(issue)), 422
    result = sample(capacity, strategy)
    return jsonify(run_id=result['run_id'], **result['sections'][mapping[stage]])


@app.errorhandler(RequestEntityTooLarge)
def rejected_size(_issue):
    return jsonify(code='PAYLOAD_TOO_LARGE', message='单据批次超过 1.5 MB'), 413


def main():
    parser = ArgumentParser(description=DISPLAY['title'])
    commands = parser.add_subparsers(dest='command', required=True)
    runner = commands.add_parser('evaluate', help='复算一个班次，并输出处置单与审计证据')
    runner.add_argument('--capacity', type=int, default=12)
    runner.add_argument('--strategy', choices=('balanced', 'focus'), default='balanced')
    runner.add_argument('--input', type=Path)
    runner.add_argument('--output', type=Path)
    runner.add_argument('--late-actuals', type=Path,
                        help='交班前补到的迟到实绩 JSON：[{key, outcome, result_day}]')
    server = commands.add_parser('serve', help='打开本地工作台')
    server.add_argument('--port', type=int, default=8000)
    args = parser.parse_args()
    if args.command == 'serve':
        from waitress import serve
        sample()
        serve(app, host='0.0.0.0', port=args.port, threads=4)
        return
    try:
        capacity, strategy = validate_parameters(args.capacity, args.strategy)
        late_actuals = ()
        if args.late_actuals:
            payload = json.loads(args.late_actuals.read_text(encoding='utf-8'))
            late_actuals = validate_late_actuals({'late_actuals': payload})
        if args.input:
            custom = open_fixture(args.input)
            result = execute(custom['records'], capacity, strategy, as_of=custom.get('as_of', 96),
                             late_actuals=late_actuals)
        else:
            if late_actuals:
                raise ValueError('迟到实绩需要同时通过 --input 提交 records')
            result = sample(capacity, strategy)
    except (ValueError, OSError) as issue:
        parser.error(str(issue))
    output = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
    if args.output:
        args.output.write_text(output, encoding='utf-8')
    else:
        print(output, end='')


if __name__ == '__main__':
    main()
