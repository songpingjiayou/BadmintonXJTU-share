"""Shared deployment: prefer 18:01, then later-to-earlier fallbacks; exclude mornings."""
import argparse
import datetime
import json
import time

import globalLogger
from campus_login import MFARequired, error_details
from daily_book import (ROOT, STATE_FILE, court_number_priority, fallback_priority, finish_order,
                        future_courts, scheduled_login_options, slot_identity, write_state)
from PlayBadminton import YiDongJiaoDa, tz, userInfoRead

TARGET_TIME = '18:01-19:00'
MODE = 'direct_18'


def run(client, dry_run=False, now=None, sleeper=time.sleep, state_path=STATE_FILE):
    now = now or (lambda: datetime.datetime.now(tz))
    current = now()
    date = (current.astimezone(tz).date() + datetime.timedelta(days=2)).isoformat()
    release = current.replace(hour=8, minute=40, second=0, microsecond=0)
    base_state = {'target_date': date, 'venue_id': client.platid, 'time': TARGET_TIME,
                  'booking_mode': MODE, 'fallback': False}
    if not dry_run and state_path.exists():
        previous = json.loads(state_path.read_text(encoding='utf-8'))
        if (previous.get('target_date') == date and previous.get('venue_id') == client.platid
                and previous.get('status') in ('submitting', 'confirmed', 'needs_payment',
                                               'needs_check', 'uncertain', 'already_booked')):
            globalLogger.logger.warning('Local order record prevents duplicate submission.')
            return 'duplicate_blocked'
    globalLogger.logger.info('Direct booking preparation: date=%s primary_time=%s; loading primary and fallback identifiers once.',
                             date, TARGET_TIME)
    try:
        metadata = client.prepare_booking_candidates(date)
        allowed = [court for court in future_courts(metadata, date, now())
                   if int(court[3].split(':')[0]) >= 12]
        preferred = sorted([court for court in allowed if court[3] == TARGET_TIME], key=court_number_priority)
        alternatives = sorted([court for court in allowed if court[3] != TARGET_TIME], key=fallback_priority)
        candidates = list({slot_identity(court): court for court in preferred + alternatives}.values())
    except Exception as error:
        if not dry_run:
            write_state(path=state_path, status='preparation_failed', **base_state, error=error_details(error))
        raise
    globalLogger.logger.info('Prepared direct candidates: %s; no availability refresh after preparation.',
                             [(court[1], court[3]) for court in candidates])
    if dry_run:
        globalLogger.logger.info('Dry run: metadata only; no order submitted.')
        return 'dry_run'
    if not candidates:
        write_state(path=state_path, status='no_target_slot', **base_state)
        return 'no_target_slot'
    while now() < release:
        sleeper(max(0, min(1, (release - now()).total_seconds())))
    last_response = None
    for index, court in enumerate(candidates, 1):
        attempt_state = {**base_state, 'time': court[3], 'fallback': court[3] != TARGET_TIME}
        globalLogger.logger.info('Direct booking attempt %s/%s: date=%s court=%s time=%s',
                                 index, len(candidates), date, court[1], court[3])
        write_state(path=state_path, status='submitting', **attempt_state, court=court[1])
        try:
            status, order_id, _ = client.book(False, court, [])
        except Exception as error:
            response = getattr(client, 'last_booking_response', None)
            write_state(path=state_path, status='uncertain', **attempt_state, court=court[1],
                        error=error_details(error), booking_response=response if isinstance(response, dict) else None)
            raise
        if status:
            result = finish_order(client, date, order_id)
            write_state(path=state_path, status=result, **attempt_state, court=court[1], order_id=order_id)
            globalLogger.logger.info('Direct booking result: %s date=%s court=%s time=%s', result, date, court[1], court[3])
            return result
        response = getattr(client, 'last_booking_response', None)
        last_response = response if isinstance(response, dict) else None
        write_state(path=state_path, status='not_booked', **attempt_state, court=court[1], booking_response=last_response)
        globalLogger.logger.info('Direct attempt declined; trying next prepared court without querying availability.')
    write_state(path=state_path, status='not_booked', **base_state,
                attempted_courts=[court[1] for court in candidates],
                attempted_slots=[{'court': court[1], 'time': court[3]} for court in candidates],
                last_booking_response=last_response)
    return 'not_booked'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dry-run', action='store_true', help='只读取场次编号，绝不下单')
    args = parser.parse_args()
    globalLogger._init()
    cfg = userInfoRead()
    client = YiDongJiaoDa(cfg['username'], cfg['pwd'], cfg['venue_id'], '', cfg.get('venue_name', ''))
    options = {} if args.dry_run else scheduled_login_options(datetime.datetime.now(tz))
    result = client.login(**options)
    write_state(path=ROOT / '.local' / 'login-status.json', **client.login_report)
    if not client.authenticated:
        globalLogger.logger.error('Direct booking login failed: %s', error_details(result))
        if isinstance(result, MFARequired):
            globalLogger.logger.error('需要用户完成短信验证：daily_book.py --prepare --mfa sms')
        return 20
    status = run(client, dry_run=args.dry_run)
    return 0 if status in ('confirmed', 'dry_run', 'duplicate_blocked') else 2


if __name__ == '__main__':
    raise SystemExit(main())
