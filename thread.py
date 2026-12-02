
from time import sleep
import datetime
from PlayBadminton import YiDongJiaoDa, bmt_for_thread, query_main, userInfoRead
import schedule

import globalLogger

def MainBook(mfa_method=None):
    cfg = userInfoRead()
    cfg['mfa_method'] = mfa_method
    client = YiDongJiaoDa(cfg['username'], cfg['pwd'], cfg.get('venue_id', cfg['floor']),
                         cfg.get('date', ''), cfg.get('venue_name', ''))
    mode = cfg['mode']
    if mode not in (0, 1, 2):
        raise ValueError('mode must be 0, 1 or 2')
    ticket = client.login(mfa_method, input if mfa_method else None)
    if not isinstance(ticket, str) or not client.authenticated:
        raise RuntimeError(f'登录失败：{ticket}；未启动预约。')
    client.search(mode)
    globalLogger.logger.info('Booking venue: %s (%s)', client.venue_name, client.platid)
    if mode == 1:
        release = datetime.datetime.strptime(cfg.get('release_time', '08:40:00'), '%H:%M:%S')
        login_time = (release - datetime.timedelta(minutes=1)).strftime('%H:%M:%S')
        job = schedule.every().day.at(login_time, 'Asia/Shanghai').do(
            bmt_for_thread, client, cfg, mode, '1', cfg['isEmail'])
        globalLogger.logger.info('Asia/Shanghai login at %s; booking at %s', login_time, cfg.get('release_time', '08:40:00'))
        while job.last_run is None:
            schedule.run_pending()
            sleep(1)
        schedule.cancel_job(job)
    else:
        while True:
            if bmt_for_thread(client, cfg, mode, '1', cfg['isEmail']):
                return
            sleep(cfg.get('scan_interval', 30))


if __name__ == '__main__':
    import argparse
    import sys
    if '--book' in sys.argv:
        parser = argparse.ArgumentParser(description='Start real booking using the config file')
        parser.add_argument('--book', action='store_true')
        parser.add_argument('--mfa', choices=['sms', 'email'], help='学校二次验证方式')
        args = parser.parse_args()
        globalLogger._init()
        MainBook(args.mfa)
    else:
        query_main()
