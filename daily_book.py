"""每天预约北京时间当天＋2天：依次首选20:01和19:01时段，备选从晚到早。"""
import argparse
import datetime
from decimal import Decimal
import json
import re
from pathlib import Path
import time

from campus_login import MFARequired, retryable_error, retry_delay, error_details
import globalLogger
from PlayBadminton import YiDongJiaoDa, tz, userInfoRead

ROOT = Path(__file__).parent
STATE_FILE = ROOT / '.local' / 'daily-state.json'
BASE = 'http://202.117.17.144:8080/web'
PREFERRED_TIMES = ('20:01-21:00', '19:01-20:00')


def scheduled_login_options(current):
    release = current.replace(hour=8, minute=40, second=0, microsecond=0)
    cutoff = release + datetime.timedelta(minutes=2)
    if not release - datetime.timedelta(minutes=5) <= current < cutoff:
        raise RuntimeError('当前不在早间预约窗口，未启动预约。')
    seconds = (cutoff - current).total_seconds()
    return {'max_attempts': int(seconds / 0.5) + 1, 'max_seconds': seconds,
            'retry_interval': 2, 'retry_not_ready': True,
            'release_in_seconds': (release - current).total_seconds()}


def write_state(path=STATE_FILE, **data):
    data['updated_at'] = datetime.datetime.now(tz).isoformat()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(path)


def target_matches(court):
    return court[3] in PREFERRED_TIMES


def court_number_priority(court):
    numbers = re.findall(r'\d+', court[1])
    number = int(numbers[-1]) if numbers else 0
    return (-number, court[1])


def fallback_priority(court):
    hour, minute = map(int, court[3].split('-')[0].split(':'))
    start = hour * 60 + minute
    # 上午已由候选过滤排除；备选开始时间越晚越优先。
    return (-start, *court_number_priority(court))


def slot_identity(court):
    return (court[-1], court[3], court[1])


def future_courts(courts, date, current):
    available = []
    for court in courts:
        try:
            start = tz.localize(datetime.datetime.strptime(date + ' ' + court[3].split('-')[0], '%Y-%m-%d %H:%M'))
        except ValueError:
            continue
        if start > current:
            available.append((start, court))
    return [list(court) + [date] for _, court in sorted(available, key=lambda item: (item[0], *court_number_priority(item[1])))]


def own_orders(client, date, timeout=None):
    options = {'timeout': timeout} if timeout is not None else {}
    response = client.session.get(BASE + '/yyuser/searchorder.html', params={
        'page': 1, 'rows': 100, 'status': '', 'iscomment': '',
        'stockSDate': date or '', 'stockEDate': date or '',
    }, **options)
    response.raise_for_status()
    rows = response.json()
    if not isinstance(rows, list):
        raise RuntimeError('无法核对已有预约，已停止，避免重复下单。')
    return rows


def matching_order(client, date, orders=None):
    for order in own_orders(client, date) if orders is None else orders:
        if str(order.get('status')) not in ('0', '1'):
            continue
        for detail in order.get('orderdetail') or []:
            stock = detail.get('stock') or {}
            service = detail.get('service') or {}
            if (str(service.get('id', stock.get('serviceid'))) == client.platid
                    and stock.get('s_date') == date):
                return order
    return None


def assert_free_slot(client, court):
    """只检查本轮库存响应中的场次和价格，不发起二次查询。"""
    snapshots = getattr(client, 'slot_snapshot', None)
    snapshot = snapshots.get((court[-1], court[0])) if isinstance(snapshots, dict) else None
    if not snapshot or snapshot.get('venue_id') != client.platid:
        raise RuntimeError('本轮查询缺少有效场次数据，已停止自动提交。')
    if snapshot.get('price') is None or Decimal(str(snapshot['price'])) != 0:
        raise RuntimeError('场次金额不是 0 元，已停止自动提交。')
    return snapshot.get('status') == '1'


def finish_order(client, date, order_id):
    """只处理服务端确认的零元订单，并以订单状态核实结果。"""
    orders = own_orders(client, date)
    order = next((row for row in orders if str(row.get('orderid')) == str(order_id)), None)
    if order is None:
        return 'needs_check'
    if str(order.get('status')) == '1':
        return 'confirmed'
    if order.get('price') is None or Decimal(str(order['price'])) != 0:
        return 'needs_payment'
    # 沿用原项目的支付流程，仅在服务端订单金额确认为零时调用。
    try:
        client.buy(order_id, '')
    except Exception:
        globalLogger.logger.warning('零元订单确认流程未完成，请在 App 的订单中核对。')
    for row in own_orders(client, date):
        if str(row.get('orderid')) == str(order_id) and str(row.get('status')) == '1':
            return 'confirmed'
    return 'needs_payment'


def run(client, cfg, dry_run=False, now=None, sleeper=time.sleep, state_path=STATE_FILE):
    now = now or (lambda: datetime.datetime.now(tz))
    current = now()
    date = (current.astimezone(tz).date() + datetime.timedelta(days=2)).isoformat()
    release = current.replace(hour=8, minute=40, second=0, microsecond=0)
    globalLogger.logger.info('Target date: Beijing today + 2 days = %s', date)
    if not dry_run and state_path.exists():
        previous = json.loads(state_path.read_text(encoding='utf-8'))
        if (previous.get('target_date') == date and previous.get('venue_id') == client.platid
                and previous.get('status') in ('submitting', 'confirmed', 'needs_payment', 'needs_check', 'uncertain', 'already_booked')):
            globalLogger.logger.warning('Previous order requires confirmation; no duplicate booking.')
            return 'duplicate_blocked'
    # main validates the scheduled start window before login. After login the
    # query stage is bounded by rounds, even when it crosses 08:42.
    if not dry_run:
        while now() < release:
            sleeper(max(0, min(1, (release - now()).total_seconds())))
    rounds = 1 if dry_run else 10
    successful_queries = 0
    last_booking_response = None
    occupied_slots = set()
    for attempt in range(rounds):
        delay = 1
        court = None
        try:
            globalLogger.logger.info('Court query round %s/%s', attempt + 1, rounds)
            client.search_date(date)
            successful_queries += 1
            available = future_courts(client.allplat.get(date, []), date, now())
            excluded_morning = [c for c in available if int(c[3].split(':')[0]) < 12]
            available = [c for c in available if int(c[3].split(':')[0]) >= 12]
            excluded_occupied = [c for c in available if slot_identity(c) in occupied_slots]
            available = [c for c in available if slot_identity(c) not in occupied_slots]
            preferred = sorted([c for c in available if target_matches(c)],
                               key=lambda c: (PREFERRED_TIMES.index(c[3]), *court_number_priority(c)))
            alternatives = sorted([c for c in available if not target_matches(c)], key=fallback_priority)
            globalLogger.logger.info('Round %s selection: date=%s preferred=%s alternatives=%s slots=%s',
                                     attempt + 1, date, len(preferred), len(alternatives),
                                     [(c[1], c[3]) for c in available])
            globalLogger.logger.info('Excluded morning slots: %s; fallback evening first (18:00+).', len(excluded_morning))
            if excluded_occupied:
                globalLogger.logger.info('Skipped previously occupied slots: %s',
                                         [(c[1], c[3]) for c in excluded_occupied])
            if dry_run:
                globalLogger.logger.info('Dry run: venue=%s date=%s preferred=%s alternative_slots=%s; no order submitted.',
                                         client.platid, date, len(preferred), len(alternatives))
                return 'dry_run'
            candidates = preferred
            if cfg.get('fallback_any_time', True):
                candidates += alternatives
            for candidate in candidates:
                if assert_free_slot(client, candidate):
                    court = candidate
                    break
        except Exception as error:
            if dry_run or not retryable_error(error, retry_not_ready=True):
                raise
            delay = retry_delay(error, 1)
            court = None
            globalLogger.logger.warning('Read failed in round %s/%s: %s', attempt + 1, rounds, error_details(error))
        if court:
            globalLogger.logger.info('Submitting selected court: date=%s court=%s time=%s fallback=%s',
                                     date, court[1], court[3], not target_matches(court))
            write_state(path=state_path, status='submitting', target_date=date,
                        venue_id=client.platid, time=court[3], court=court[1], fallback=not target_matches(court))
            try:
                status, order_id, _ = client.book(False, court, [])
            except Exception as error:
                response = getattr(client, 'last_booking_response', None)
                write_state(path=state_path, status='uncertain', target_date=date, venue_id=client.platid,
                            time=court[3], court=court[1], error=error_details(error),
                            booking_response=response if isinstance(response, dict) else None)
                raise
            if status:
                confirmed_started = time.monotonic()
                result = finish_order(client, date, order_id)
                globalLogger.logger.info('Post-submit order confirmation: %.3fs', time.monotonic() - confirmed_started)
                write_state(path=state_path, status=result, target_date=date,
                            venue_id=client.platid, time=court[3], court=court[1],
                            fallback=not target_matches(court), order_id=order_id)
                globalLogger.logger.info('Booking result: %s date=%s time=%s fallback=%s',
                                         result, date, court[3], not target_matches(court))
                return result
            response = getattr(client, 'last_booking_response', None)
            last_booking_response = response if isinstance(response, dict) else None
            if (last_booking_response and str(last_booking_response.get('result')) == '0'
                    and str(last_booking_response.get('message', '')).strip().rstrip('。！!.')
                    in ('已被预订', '已被预约', '场地已被预订', '场地已被预约')):
                occupied_slots.add(slot_identity(court))
                globalLogger.logger.info('Server confirmed occupied slot; excluded for this run: date=%s court=%s time=%s',
                                         date, court[1], court[3])
            write_state(path=state_path, status='not_booked', target_date=date, venue_id=client.platid,
                        time=court[3], court=court[1], booking_response=last_booking_response)
            # 明确未创建订单时，立即重新查询实时空场；不复用旧候选直接重放提交。
            delay = 0
            globalLogger.logger.info('Booking declined; refreshing availability immediately in the next round.')
        if attempt + 1 < rounds and delay > 0:
            sleeper(delay)
    result = 'no_slot' if successful_queries else 'query_failed'
    write_state(path=state_path, status=result, target_date=date, venue_id=client.platid,
                time=PREFERRED_TIMES[0], query_rounds=rounds, last_booking_response=last_booking_response)
    globalLogger.logger.info('Query limit reached (%s rounds): %s', rounds, result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dry-run', action='store_true', help='登录并查询，绝不下单')
    parser.add_argument('--prepare', action='store_true', help='交互登录并加密保存会话')
    parser.add_argument('--mfa', choices=['sms', 'email'])
    args = parser.parse_args()
    if args.mfa and not args.prepare:
        parser.error('--mfa 仅能与 --prepare 同时使用')
    globalLogger._init()
    cfg = userInfoRead()
    client = YiDongJiaoDa(cfg['username'], cfg['pwd'], cfg['venue_id'], '', cfg.get('venue_name', ''))
    options = {} if args.prepare or args.dry_run else scheduled_login_options(datetime.datetime.now(tz))
    if options:
        globalLogger.logger.info('早间登录检查：通常超时 5s、重试等待 2s；08:39:50–08:40:10 超时 1s、等待 0.5s，'
                                 '等待对齐 08:40，限流遵循 Retry-After；登录截止 08:42，不提前下单。')
    result = client.login(args.mfa, input if args.prepare and args.mfa else None, **options)
    if not client.authenticated:
        status = 'mfa_required' if isinstance(result, MFARequired) else 'login_failed'
        # 不覆盖已有订单幂等记录，登录失败单独记录。
        write_state(path=ROOT / '.local' / 'login-status.json', **client.login_report)
        globalLogger.logger.error('登录未完成：%s，详情 %s', status, client.login_report)
        if isinstance(result, MFARequired):
            globalLogger.logger.error('需要人工验证：运行 daily_book.py --prepare --mfa sms')
        return 20
    write_state(path=ROOT / '.local' / 'login-status.json', **client.login_report)
    if args.prepare:
        globalLogger.logger.info('登录会话已加密保存。')
        return 0
    status = run(client, cfg, dry_run=args.dry_run)
    return 0 if status in ('confirmed', 'already_booked', 'dry_run', 'no_slot') else 2


if __name__ == '__main__':
    raise SystemExit(main())
