from typing import Any
from datetime import datetime, timezone, timedelta
from flask import Flask, jsonify, Response
from PIL import Image, ImageDraw, ImageFont
from apscheduler.schedulers.background import BackgroundScheduler

import requests
import time
import logging


API_BASE = "https://api.jolpi.ca/ergast/f1"
YEAR = 'current'
UPDATE_INTERVAL = 3600 # 缓存更新间隔，1小时


app = Flask(__name__)

# 128 x 250 datasheet says 250x122
WIDTH = 250
HEIGHT = 128

LEFT_POS = 2
RIGHT_POS = 175

OFFSET = 5

TEST_MONTH = 3
TEST_DAY = 7
TEST_HOUR = 19
TEST_MIN = 0


CONSTRUCTOR_CODE_DICT = {
    'mercedes': 'AMG',
    'ferrari': 'SF',
    'mclaren': 'MCL',
    'haas': 'HAS',
    'red_bull': 'RBR',
    'rb': 'RB',
    'alpine': 'ALP',
    'audi': 'AUD',
    'williams': 'WIL',
    'cadillac': 'CAD',
    'aston_martin': "AMR"
}

DURATION = {
    'sprint_qualifying': 60,
    'sprint': 40,
    'qualifying': 60,
    'race': 120
}


cache: dict[str, Any] = {
    'last_updated': None,
    'schedule': None,
    'last_race_result': None,
    'next_race_info': None,
    'wdc_standings': None,
    'wcc_standings': None,
    'sprint_p1': None,
    'qualifying_pole': None,
}


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def parse_time(date_str, time_str=None):
    if not date_str:
        return None
    if time_str:
        dt_str = f"{date_str}T{time_str.replace('Z', '')}"
    else:
        dt_str = f"{date_str}T00:00:00"
    # 解析为 naive datetime
    naive_dt = datetime.fromisoformat(dt_str)
    # 添加UTC时区信息
    return naive_dt.replace(tzinfo=timezone.utc)


def fetch_json(url):
    try:
        headers = {'User-Agent': 'RaspberryPi-F1-Server/1.0'}
        resp = requests.get(url, headers=headers, timeout=10)
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        logger.error(f'请求失败 {url}: {str(e)}')
        return None


def update_schedule():
    # 获取赛季赛程
    logger.info("Refreshing race schedule...")
    try:
        schedule_url = f"{API_BASE}/{YEAR}/races.json"
        schedule_data = fetch_json(schedule_url)
        if schedule_data:
            cache['schedule'] = schedule_data['MRData']['RaceTable']['Races']
            logger.info(f"Succeeded in loading schedule of {len(cache['schedule'])} races. ")
        else:
            logger.error("Failed to load race schedule")
    except Exception as e:
        logger.error(f"Failed to refresh race schedule: {str(e)}")


def update_race_result():
    # 获取上一场正赛结果
    logger.info("Refreshing race result...")
    try:
        result_url = f"{API_BASE}/{YEAR}/last/results.json"
        result = fetch_json(result_url)
        if result:
            cache['last_race_result'] = result['MRData']['RaceTable']['Races'][0]
            logger.info(f"Succeeded in loading result of last race. {cache['last_race_result']['Results'][0]['Driver']['code']} claimed victory in {cache['last_race_result']['raceName']}. ")
        else:
            logger.error("Failed to load result of last race. ")
    except Exception as e:
        logger.error(f"Failed to refresh race result: {str(e)}")


def update_wdc_ranking():
    # 获取WDC排名
    logger.info("Refreshing WDC ranking...")
    try:
        wdc_ranking_url = f"{API_BASE}/{YEAR}/driverstandings.json"
        wdc_ranking = fetch_json(wdc_ranking_url)
        if wdc_ranking:
            cache['wdc_standings'] = wdc_ranking['MRData']['StandingsTable']['StandingsLists'][0]['DriverStandings']
            logger.info("Succeeded in loading WDC ranking. ")
        else:
            logger.error("Failed to load WDC ranking. ")
    except Exception as e:
        logger.error(f"Failed to refresh WDC ranking: {str(e)}")


def update_wcc_ranking():
    # 获取WCC排名
    logger.info("Refreshing WCC ranking...")
    try:
        wdc_ranking_url = f"{API_BASE}/{YEAR}/constructorstandings.json"
        wdc_ranking = fetch_json(wdc_ranking_url)
        if wdc_ranking:
            cache['wcc_standings'] = wdc_ranking['MRData']['StandingsTable']['StandingsLists'][0]['ConstructorStandings']
            logger.info("Succeeded in loading WCC ranking. ")
        else:
            logger.error("Failed to load WCC ranking. ")
    except Exception as e:
        logger.error(f"Failed to refresh WCC ranking: {str(e)}")


def update_sprint(round_no):
    logger.info("Refreshing Sprint data...")
    try:
        sprint_url = f"{API_BASE}/{YEAR}/{round_no}/sprint.json"
        sprint_data = fetch_json(sprint_url)
        if sprint_data and 'RaceTable' in sprint_data['MRData']:
            races = sprint_data['MRData']['RaceTable'].get('Races', [])
            if races and 'SprintResults' in races[0]:
                sprint_results = races[0]['SprintResults']
                sprint_p1 = next(
                    (r for r in sprint_results if r.get('position') == '1'),
                    None
                )
                if sprint_p1:
                    cache['sprint_p1'] = sprint_p1
                logger.info(f"Succeeded in loading sprint data. {cache['sprint_p1']['Driver']['code']} claimed victory. ")
    except Exception as e:
        logger.error(f"Failed to refresh sprint data: {str(e)}")


def update_quali(round_no):
    logger.info("Refreshing Qualifying data...")
    try:
        pole_url = f"{API_BASE}/{YEAR}/{round_no}/qualifying.json"
        pole_data = fetch_json(pole_url)
        if pole_data and 'RaceTable' in pole_data['MRData']:
            races = pole_data['MRData']['RaceTable'].get('Races', [])
            if races and 'QualifyingResults' in races[0]:
                cache['qualifying_pole'] = races[0]['QualifyingResults'][0] # 杆位
                logger.info(f"Succeeded in loading qualifying data. {cache['qualifying_pole']['Driver']['code']} wins pole position. ")
    except Exception as e:
        logger.error(f"Failed to refresh qualifying data: {str(e)}")


def update_cache():
    logger.info("Refreshing F1 data cache...")
    update_schedule()
    update_race_result()
    update_wdc_ranking()
    update_wcc_ranking()
    
    try:
        if cache['schedule']:
            now = datetime.now(timezone.utc)
            # now = datetime(2026, TEST_MONTH, TEST_DAY, TEST_HOUR, TEST_MIN, 0, tzinfo=timezone(timedelta(hours=8)))
            next_race = None
            for race in cache['schedule']:
                race_date_str = race['date'] + 'T' + race.get('time', '00:00:00Z').replace('Z', '')
                naive_dt = datetime.fromisoformat(race_date_str)
                race_dt = naive_dt.replace(tzinfo=timezone.utc)
                
                if race_dt > now:
                    next_race = race
                    break
            if next_race:
                cache['next_race_round'] = next_race['round']
                cache['next_race_info'] = {
                    'race_name': next_race['raceName'],
                    'qualifying': next_race.get('Qualifying'),
                    'sprint_qualifying': next_race.get('SprintQualifying'),
                    'sprint': next_race.get('Sprint'),
                    'race': { 'date': next_race['date'], 'time': next_race.get('time')}
                }
                
                update_sprint(next_race['round'])
                update_quali(next_race['round'])
        else:
            logger.warning("No race data. Failed to determine next race. ")
            
        cache['last_updated'] = datetime.now().isoformat()
        logger.info("Succeeded in refreshing cache. ")
    except Exception as e:
        logger.error(f"Failed to refresh cache: {str(e)}")


def determine_phase():
    now = datetime.now(timezone.utc)
    # now = datetime(2026, TEST_MONTH, TEST_DAY, TEST_HOUR, TEST_MIN, 0, tzinfo=timezone(timedelta(hours=8)))
    if not cache.get('next_race_info'):
        return 'unknown'
    
    def get_dt(event):
        if not event:
            return None
        return parse_time(event.get('date'), event.get('time'))
    
    info = cache['next_race_info']
    race_time = parse_time(info['race']['date'], info['race'].get('time'))
    race_time = race_time if race_time is None else race_time + timedelta(minutes=DURATION['race'])
    quali_time = None
    if info.get('qualifying'):
        quali_time = parse_time(info['qualifying']['date'], info['qualifying'].get('time'))
        quali_time = quali_time if quali_time is None else quali_time + timedelta(minutes=DURATION['qualifying'])
    sprint_quali_time = None
    if info.get('sprint_qualifying'):
        sprint_quali_time = parse_time(info['sprint_qualifying']['date'], info['sprint_qualifying'].get('time'))
        sprint_quali_time = sprint_quali_time if sprint_quali_time is None else sprint_quali_time + timedelta(minutes=DURATION['sprint_qualifying'])
    sprint_time = None
    if info.get('sprint'):
        sprint_time = parse_time(info['sprint']['date'], info['sprint'].get('time'))
        sprint_time = sprint_time if sprint_time is None else sprint_time + timedelta(minutes=DURATION['sprint'])
        
    if sprint_quali_time and sprint_time and quali_time and race_time:
        if now < sprint_quali_time:
            return 'before_sq'
        if sprint_quali_time <= now < sprint_time:
            return 'after_sq_before_s'
        if sprint_time <= now < quali_time:
            return 'after_s_before_q'
        if quali_time <= now < race_time:
            return 'after_q_before_r'
        if now >= race_time:
            return 'after_race'
    elif quali_time and race_time:
        if now < quali_time:
            return 'before_qualifying'
        elif race_time and now < race_time:
            return 'after_qualifying_before_race'
        else:
            # 正赛结束后，可能进入下一周期，暂时返回赛后
            return 'after_race'
    return 'unknown'


def build_response_data():
    phase = determine_phase()
    data = {
        'today': datetime.now(timezone.utc).astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m-%d"),
        'phase': phase,
        'last_updated': cache['last_updated'],
        'next_race_name': cache.get('next_race_info', {}).get('race_name'),
        'last_race_name': None,
        'race_times': {},
        'wcc_ranking': [],
        'wdc_ranking': [],
        'last_race_podium': [],
        'sprint_p1': None,
        'pole': None,
    }
    
    if data['next_race_name']:
        data['next_race_name'] = data['next_race_name'].replace('Grand Prix', 'GP')
    
    if cache.get('last_race_result'):
        data['last_race_name'] = cache['last_race_result']['raceName'].replace('Grand Prix', 'GP')
    
    # 最近的比赛周各环节时间
    if cache.get('next_race_info'):
        info = cache['next_race_info']
        if info.get('sprint_qualifying'):
            sprint_quali_time_str = info['sprint_qualifying']['date'] + 'T' + info['sprint_qualifying'].get('time', '00:00:00Z')
            sprint_quali_dt = datetime.strptime(sprint_quali_time_str, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            data['race_times']['sprint_qualifying'] = sprint_quali_dt.astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")
        if info.get('sprint'):
            sprint_time_str = info['sprint']['date'] + 'T' + info['sprint'].get('time', '00:00:00Z')
            sprint_dt = datetime.strptime(sprint_time_str, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            data['race_times']['sprint'] = sprint_dt.astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")
        if info.get('qualifying'):
            quali_time_str = info['qualifying']['date'] + 'T' + info['qualifying'].get('time', '00:00:00Z')
            quali_dt = datetime.strptime(quali_time_str, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            data['race_times']['qualifying'] = quali_dt.astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")
        
        race_time_str = info['race']['date'] + 'T' + info['race'].get('time', '00:00:00Z')
        race_dt = datetime.strptime(race_time_str, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        data['race_times']['race'] = race_dt.astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")
    
    # WDC Top 3
    if cache.get('wdc_standings'):
        data['wdc_ranking'] = [
            {
                'position': s['position'],
                'givenName': s['Driver']['givenName'],
                'familyName': s['Driver']['familyName'],
                'code': s['Driver']['code'],
                'points': s['points']
            } for s in cache['wdc_standings']
        ]
    
    # WCC Top 3
    if cache.get('wcc_standings'):
        data['wcc_ranking'] = [
            {
                'position': s['position'],
                'code': CONSTRUCTOR_CODE_DICT[s['Constructor']['constructorId']],
                'points': s['points']
            } for s in cache['wcc_standings']
        ]
    
    # 上一场比赛领奖台
    if cache.get('last_race_result'):
        results = cache['last_race_result'].get('Results', [])
        data['last_race_podium'] = [
            {
                'position': r['position'],
                'givenName': r['Driver']['givenName'],
                'familyName': r['Driver']['familyName'],
                'code': r['Driver']['code']
            } for r in results[:3]
        ]
        
    # 本场比赛结果
    if cache.get('sprint_p1'):
        p1 = cache['sprint_p1']
        data['sprint_p1'] = {
            'code': p1['Driver']['code']
        }
        
    if cache.get('qualifying_pole'):
        p = cache['qualifying_pole']
        data['pole'] = {
            'position': p['position'],
            'givenName': p['Driver']['givenName'],
            'familyName': p['Driver']['familyName'],
            'code': p['Driver']['code'],
            'q1': p.get('Q1'),
            'q2': p.get('Q2'),
            'q3': p.get('Q3')
        }
        
    return data


def draw_logo(img):
    f1_logo = Image.open("f1_logo.png")
    f1_logo.thumbnail((70, 40))
    bw = f1_logo.convert('1')
    
    img.paste(bw, (93, 30))


def draw_next_race(draw, response_data):
    def draw_race_title():
        draw.text((LEFT_POS, OFFSET), f"Next: {response_data['next_race_name']}")
    
    def draw_race_sections():
        def get_race_time(response_data):
            times = response_data['race_times']
            quali_time = times['qualifying']
            race_time = times['race']
            sq_time = times['sprint_qualifying'] if 'sprint' in times else None
            sprint_time = times['sprint'] if 'sprint' in times else None
            return sq_time, sprint_time, quali_time, race_time
        
        y = OFFSET + 2
        sq_time, sprint_time, quali_time, race_time = get_race_time(response_data)
        match response_data['phase']:
            case 'before_qualifying':
                races = [
                    ('Q', quali_time[5:16]),
                    ('R', race_time[5:16])
                ]
                
                for n, t in races:
                    y += 12
                    draw.text((LEFT_POS, y), n)
                    draw.text((LEFT_POS + 20, y), t)
                
            case 'after_qualifying_before_race':                
                races = [
                    ('Q', f"POLE: {response_data['pole']['code']}"),
                    ('R', race_time[5:16])
                ]
                
                for n, t in races:
                    y += 12
                    draw.text((LEFT_POS, y), n)
                    draw.text((LEFT_POS + 20, y), t)
            case 'before_sq': 
                races = [
                    ('SQ', sq_time[5:16] if sq_time else ""),
                    ('S', sprint_time[5:16] if sprint_time else ""),
                    ('Q', quali_time[5:16]),
                    ('R', race_time[5:16])
                ]
                
                for n, t in races:
                    y += 12
                    draw.text((LEFT_POS, y), n)
                    draw.text((LEFT_POS + 20, y), t)
            case 'after_sq_before_s':
                races = [
                    ('S', sprint_time[5:16] if sprint_time else ""),
                    ('Q', quali_time[5:16]),
                    ('R', race_time[5:16])
                ]
                
                for n, t in races:
                    y += 12
                    draw.text((LEFT_POS, y), n)
                    draw.text((LEFT_POS + 20, y), t)
            case 'after_s_before_q':
                races = [
                    ('S', f"P1: {response_data['sprint_p1']['code']}"),
                    ('Q', quali_time[5:16]),
                    ('R', race_time[5:16])
                ]
                
                for n, t in races:
                    y += 12
                    draw.text((LEFT_POS, y), n)
                    draw.text((LEFT_POS + 20, y), t)
            case 'after_q_before_r':
                races = [
                    ('S', f"P1: {response_data['sprint_p1']['code']}"),
                    ('Q', f"POLE: {response_data['pole']['code']}"),
                    ('R', race_time[5:16])
                ]
                
                for n, t in races:
                    y += 12
                    draw.text((LEFT_POS, y), n)
                    draw.text((LEFT_POS + 20, y), t)
            case 'after_race':
                # just in case
                if 'sprint' in response_data['race_times']:
                    races = [
                        ('SQ', sq_time[5:16] if sq_time else ""),
                        ('S', sprint_time[5:16] if sprint_time else ""),
                        ('Q', quali_time[5:16]),
                        ('R', race_time[5:16])
                    ]
                    
                    for n, t in races:
                        y += 12
                        draw.text((LEFT_POS, y), n)
                        draw.text((LEFT_POS + 20, y), t)
                else:
                    races = [
                        ('Q', quali_time[5:16]),
                        ('R', race_time[5:16])
                    ]
                    
                    for n, t in races:
                        y += 12
                        draw.text((LEFT_POS, y), n)
                        draw.text((LEFT_POS + 20, y), t)
            case _:
                pass
    
    y = 0
    draw_race_title()
    draw_race_sections()
    

def draw_podium(draw, response_data):
    MIDDLE_POS = 90
    PODIUM_BOTTOM = 105 + OFFSET
    PODIUM_WIDTH = 24
    PODIUM_HEIGHT = 8
    
    last_race_podium = response_data['last_race_podium']
    
    if last_race_podium:
        # 1st
        draw.rectangle((MIDDLE_POS + PODIUM_WIDTH, PODIUM_BOTTOM - 3 * PODIUM_HEIGHT, MIDDLE_POS + 2 * PODIUM_WIDTH, PODIUM_BOTTOM), outline=0)
        draw.text((MIDDLE_POS + PODIUM_WIDTH + 3, PODIUM_BOTTOM - 3 * PODIUM_HEIGHT - 12), last_race_podium[0]['code'])
        # 2nd
        draw.rectangle((MIDDLE_POS, PODIUM_BOTTOM - 2 * PODIUM_HEIGHT, MIDDLE_POS + PODIUM_WIDTH, PODIUM_BOTTOM), outline=0)
        draw.text((MIDDLE_POS + 3, PODIUM_BOTTOM - 2 * PODIUM_HEIGHT - 12), last_race_podium[1]['code'])
        # 3rd
        draw.rectangle((MIDDLE_POS + 2 * PODIUM_WIDTH, PODIUM_BOTTOM - PODIUM_HEIGHT, MIDDLE_POS + 3 * PODIUM_WIDTH, PODIUM_BOTTOM), outline=0)
        draw.text((MIDDLE_POS + 2 * PODIUM_WIDTH + 3, PODIUM_BOTTOM - PODIUM_HEIGHT - 12), last_race_podium[2]['code'])
    
        draw.text((MIDDLE_POS, 108 + OFFSET), response_data['last_race_name'])


def draw_wcc_ranking(draw, response_data):
    y = 72 + OFFSET
    draw.text((LEFT_POS, y), "Top 3 Teams:")
    
    team_scores = [(c['code'], c['points']) for c in response_data['wcc_ranking'][:3]]
    
    for i, ts in enumerate(team_scores, start=1):
        n, s = ts
        y += 12
        draw.text((LEFT_POS, y), f"#{i} {n}", fill=0)
        draw.text((LEFT_POS + 40, y), f"- {s}", fill=0)


def draw_wdc_ranking(draw, response_data):
    y = 0 + OFFSET
    draw.text((RIGHT_POS, y), "Top 9 Drivers:")
    
    driver_scores = [(d['code'], d['points']) for d in response_data['wdc_ranking'][:9]]

    for i, ds in enumerate(driver_scores, start=1):
        n, s = ds
        y += 12
        draw.text((RIGHT_POS, y), f"#{i} {n}", fill=0)
        draw.text((RIGHT_POS + 40, y), f"- {s}", fill=0)

def create_f1_display(response_data):
    img = Image.new('1', (WIDTH, HEIGHT), 1)  # 1 = 白色背景（在 1-bit 模式下）
    draw = ImageDraw.Draw(img)
    try:
        # 使用默认字体（可能不支持中文，显示为方框）
        font_small = ImageFont.load_default()
        font_medium = ImageFont.load_default()
        font_large = ImageFont.load_default()
    except:
        font_small = font_medium = font_large = ImageFont.load_default()
        
    draw_logo(img)
    draw_podium(draw, response_data)
    draw_wcc_ranking(draw, response_data)
    draw_wdc_ranking(draw, response_data)
    draw_next_race(draw, response_data)
    
    img = img.rotate(-90, expand=True)
    
    return img


scheduler = BackgroundScheduler()
scheduler.add_job(func=update_cache, trigger="interval", seconds=UPDATE_INTERVAL)
scheduler.start()

@app.route('/f1/status', methods=['GET'])
def get_f1_status():
    return jsonify(build_response_data())

@app.route('/f1/display', methods=['GET'])
def get_display_img():
    img = create_f1_display(build_response_data())
    img_bytes = img.tobytes()
    return Response(img_bytes, mimetype='application/octet-stream')

@app.route('/ok', methods=['GET'])
def ok():
    return jsonify({'status': 'ok'})

@app.route('/health', methods=['GET'])
def health():
    return jsonify({'status': 'ok', 'last_updated': cache['last_updated']})


if __name__ == "__main__":
    update_cache()
    app.run(host='0.0.0.0', port=5000, debug=False)
