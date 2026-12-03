"""Deterministic checks that need the decompiled workspace, not just facts paths.

They run without AI: cheap, repeatable, and every claim points at a file/line.
"""
import fnmatch
import json
import re
from pathlib import Path

from ..documents import normalize_ads_document
from ..placement_policy import PLACEMENT_ALIASES
from ..utils import read_text
from .code_facts import absence_is_conclusive, app_roots, code_profile, limits_note


def _line_of(text, key):
    needle = f'"{key}"'
    for number, line in enumerate(text.splitlines(), 1):
        if needle in line:
            return number, line.strip()
    return 1, ''


def _evidence(file, line, excerpt):
    return {'file': file, 'line': line, 'excerpt': excerpt, 'verified': True}


def _ua_value(config):
    """UA flag of one placement: the app's JSON adapter reads `enable_ua_check`; accept camelCase too."""
    for name in ('enable_ua_check', 'enableUaCheck'):
        if isinstance(config.get(name), bool):
            return config[name]
    return None


def ad_config_flags(rule, facts, documents, workspace):
    """isEnable follows ADS SCRIPTS state; enable_ua_check is true only for the listed placements."""
    files = rule.params.get('files', ['ad_config.json', 'ad_config_debug.json'])
    ua_patterns = rule.params.get('ua_check_true', [])
    ads = normalize_ads_document((documents or {}).get('ads_scripts', {}))
    rows = {row['name']: row for row in (ads.get('placements') or []) if isinstance(row, dict) and row.get('name')} \
        if isinstance(ads, dict) else {}
    optional = {name.lower() for name in rule.params.get('optional', ['inter_onboarding'])}
    issues, evidence, checked = [], [], []
    for name in files:
        config = facts.get('assets', {}).get('json', {}).get(name)
        if not isinstance(config, dict):
            continue
        relative = f'resources/assets/{name}'
        try:
            text = read_text(Path(workspace) / relative) if workspace else ''
        except OSError:
            text = ''
        checked.append(name)
        for key, value in config.items():
            if not isinstance(value, dict) or 'id' not in value:
                continue
            line, excerpt = _line_of(text, key)
            ua_expected = any(fnmatch.fnmatch(key, pattern) for pattern in ua_patterns)
            ua_value = _ua_value(value)
            ua_actual = ua_value is True
            if ua_actual != ua_expected:
                issues.append({'file': name, 'placement': key, 'field': 'enable_ua_check',
                               'expected': ua_expected, 'actual': 'không khai báo (mặc định false)' if ua_value is None else ua_value})
                evidence.append(_evidence(relative, line, excerpt))
            row = rows.get(key) or next((rows[a] for a in PLACEMENT_ALIASES.get(key, ()) if a in rows), None)
            if row and key.lower() not in optional and row.get('state') in {'active', 'disabled'}:
                enable_expected = row['state'] == 'active'
                if value.get('isEnable') is not enable_expected:
                    issues.append({'file': name, 'placement': key, 'field': 'isEnable',
                                   'expected': enable_expected, 'actual': value.get('isEnable')})
                    evidence.append(_evidence(relative, line, excerpt))
    finding_fields = {'expected': {'enable_ua_check_true': ua_patterns, 'isEnable': 'theo trạng thái ADS SCRIPTS'
                                   if rows else 'chưa có ADS SCRIPTS, chỉ kiểm enable_ua_check'}}
    if not checked:
        return dict(finding_fields, status='UNKNOWN', reason='missing_fact',
                    reasoning='Không tìm thấy ad_config.json/ad_config_debug.json trong assets của APK.',
                    marketing_summary='Không tìm thấy file cấu hình quảng cáo trong app, cần dev kiểm tra.')
    ua_bad = sorted({i['placement'] for i in issues if i['field'] == 'enable_ua_check'})
    enable_bad = sorted({i['placement'] for i in issues if i['field'] == 'isEnable'})
    if not issues:
        return dict(finding_fields, status='PASS', actual={'files': checked},
                    reasoning=f"Kết luận: isEnable và enable_ua_check đúng yêu cầu trong {', '.join(checked)}.",
                    marketing_summary='Cờ bật/tắt quảng cáo và kiểm tra người dùng UA trong app đã đúng yêu cầu.')
    parts = []
    if ua_bad:
        parts.append('enable_ua_check sai ở ' + ', '.join(ua_bad))
    if enable_bad:
        parts.append('isEnable lệch ADS SCRIPTS ở ' + ', '.join(enable_bad))
    plain = []
    if ua_bad:
        plain.append(f'{len(ua_bad)} vị trí quảng cáo chưa đặt đúng chế độ kiểm tra người dùng UA '
                     '(chỉ 4 native full screen Onboarding được bật), nên có thể hiện quảng cáo sai nhóm người dùng')
    if enable_bad:
        plain.append(f'{len(enable_bad)} vị trí quảng cáo bật/tắt khác ADS SCRIPTS')
    return dict(finding_fields, status='FAIL', actual={'files': checked, 'issues': issues}, evidence=evidence[:40],
                reasoning='Kết luận: ' + '; '.join(parts) + '.\nCần sửa: chỉnh giá trị trong '
                          + ', '.join(sorted({i['file'] for i in issues})) + ' theo yêu cầu.',
                marketing_summary='; '.join(plain) + '.')


def language_dev_toggle(rule, facts, documents, workspace):
    """The Language screen title must open the DevConfig admin/organic toggle (Unlimited ads bypass)."""
    marker = rule.params.get('marker', 'setOnAdminAdToggleListener')
    sources = Path(workspace or '') / 'sources'
    if not workspace or not sources.is_dir():
        return {'status': 'UNKNOWN', 'reason': 'missing_fact', 'reasoning': 'Không có thư mục sources đã giải mã.'}
    library = any(sources.glob('com/itg/devconfig/**/*.java'))
    hits, screens = [], []
    for path in sources.rglob('*.java'):
        relative = path.relative_to(workspace).as_posix()
        name = path.name.lower()
        if 'language' not in name or '/itg/devconfig/' in relative:
            continue
        if name.endswith(('activity.java', 'fragment.java')):
            screens.append(relative)
        try:
            for number, line in enumerate(read_text(path).splitlines(), 1):
                if marker in line:
                    hits.append(_evidence(relative, number, line.strip()))
        except OSError:
            continue
    if hits:
        return {'status': 'PASS', 'actual': {'files': sorted({h['file'] for h in hits})}, 'evidence': hits[:5],
                'reasoning': f'Kết luận: màn Language đã gắn mở Dev setting ({marker}).',
                'marketing_summary': 'Màn chọn ngôn ngữ đã gắn mở Dev setting, có thể bật Unlimited ads để test.'}
    if not screens:
        return {'status': 'UNKNOWN', 'reason': 'missing_fact',
                'reasoning': 'Không xác định được màn Language trong mã đã giải mã (có thể bị obfuscate).',
                'marketing_summary': 'Chưa tìm được màn chọn ngôn ngữ trong app, cần dev kiểm tra Dev setting.'}
    # Obfuscation renames the extension function: a touch/click listener on the title of the
    # Language screen next to the DevConfig library is the same hook, so do not call it missing.
    title_hook = re.compile(r'(?:tvTitle|toolbarTitle\w*|title\w*)\.setOn(?:Touch|LongClick|Click)Listener\(', re.I)
    suspects = []
    for relative in screens:
        try:
            for number, line in enumerate(read_text(Path(workspace) / relative).splitlines(), 1):
                if title_hook.search(line):
                    suspects.append(_evidence(relative, number, line.strip()))
        except OSError:
            continue
    if suspects and library:
        return {'status': 'UNKNOWN', 'reason': 'obfuscated', 'actual': {'candidates': [s['file'] + ':' + str(s['line']) for s in suspects[:3]]},
                'evidence': suspects[:3],
                'reasoning': 'Kết luận: không thấy tên hàm ' + marker + ' (có thể đã bị làm rối), nhưng tiêu đề màn Language đang gắn '
                             'một listener chạm/nhấn và app có thư viện DevConfig. Cần dev xác nhận đó là Dev setting.',
                'marketing_summary': 'Màn chọn ngôn ngữ có vẻ đã gắn Dev setting nhưng tên hàm bị làm rối nên tool chưa xác nhận được, cần dev kiểm tra.'}
    if not absence_is_conclusive(code_profile(workspace, app_roots(facts)), 'name'):
        return {'status': 'UNKNOWN', 'reason': 'obfuscated', 'actual': {'language_screens': screens[:5], 'devconfig_library': library},
                'reasoning': 'Kết luận: không thấy ' + marker + ' trong màn Language; tên hàm có thể bị làm rối nên chưa coi là thiếu. Cần dev xác nhận.',
                'marketing_summary': 'Chưa xác nhận được Dev setting ở màn chọn ngôn ngữ vì mã bị làm rối, cần dev kiểm tra.'}
    return {'status': 'FAIL', 'actual': {'language_screens': screens[:5], 'devconfig_library': library},
            'reasoning': 'Kết luận: màn Language chưa gắn ' + marker
                         + ('' if library else '; app cũng chưa tích hợp thư viện DevConfig') + '.\n'
                         + 'Cần sửa: gắn setOnAdminAdToggleListener vào tiêu đề màn Language như base.',
            'marketing_summary': 'Màn chọn ngôn ngữ chưa gắn mở Dev setting, nên không bật được Unlimited ads '
                                 '(luôn coi là người dùng non-organic) để test quảng cáo.'}


def _app_sources(workspace, facts):
    """Every decompiled source: the applicationId often differs from the code package
    (e.g. a template package) and obfuscated apps spread code over short package names, so
    restricting to the manifest package produced false "missing" results."""
    root = Path(workspace or '')
    return root / 'sources', root


def _grep(workspace, facts, pattern, limit=20):
    base, root = _app_sources(workspace, facts)
    regex = re.compile(pattern)
    hits = []
    if not base.is_dir():
        return None
    for path in sorted(base.rglob('*.java')):
        try:
            for number, line in enumerate(read_text(path).splitlines(), 1):
                match = regex.search(line)
                if match:
                    hits.append((path.relative_to(root).as_posix(), number, line.strip(), match))
                    if len(hits) >= limit:
                        return hits
        except OSError:
            continue
    return hits


def _consent_module(rule, workspace, facts):
    """Consent setup the base requires: the GDPR/UMP module and its tracking events.

    Package folders of the module and string literals of the events survive R8, so this part is
    decided by code, not by the AI. Returns None when the rule does not ask for consent.
    """
    spec = rule.params.get('consent')
    if not spec:
        return None
    sources = Path(workspace or '') / 'sources'
    modules = [m for m in spec.get('module', []) if (sources / m).is_dir() and any((sources / m).rglob('*.java'))]
    events, evidence = [], []
    for name in spec.get('events', []):
        hits = _grep(workspace, facts, r'"[a-z_]*' + re.escape(name) + r'[a-z0-9_]*"', limit=1)
        if hits:
            events.append(name)
            evidence.append(_evidence(hits[0][0], hits[0][1], hits[0][2]))
    return {'modules': modules, 'events': events, 'missing_events': [e for e in spec.get('events', []) if e not in events],
            'evidence': evidence[:2]}


def remote_config_keys(rule, facts, documents, workspace):
    """Remote Config keys the base reads must exist in the app, and the consent module must be present."""
    required = rule.params.get('required', [])
    optional = rule.params.get('optional', [])
    found, missing, evidence = {}, [], []
    for key in required + optional:
        hits = _grep(workspace, facts, r'"' + re.escape(key) + r'"', limit=1)
        if hits is None:
            return {'status': 'UNKNOWN', 'reason': 'missing_fact',
                    'reasoning': 'Không có thư mục sources đã giải mã để kiểm key Remote Config và consent.'}
        if hits:
            found[key] = f'{hits[0][0]}:{hits[0][1]}'
            evidence.append(_evidence(hits[0][0], hits[0][1], hits[0][2]))
        elif key in required:
            missing.append(key)
    consent = _consent_module(rule, workspace, facts)
    expected = {'required': required, 'optional': optional}
    actual = {'found': found}
    if consent is not None:
        expected['consent'] = {'module': rule.params['consent'].get('module', []),
                               'events': rule.params['consent'].get('events', [])}
        actual['consent'] = {k: consent[k] for k in ('modules', 'events', 'missing_events')}
        evidence += consent['evidence']
    profile = code_profile(workspace, app_roots(facts))
    conclusive = absence_is_conclusive(profile, 'literal')
    consent_missing = consent is not None and not consent['modules'] and not consent['events']
    problems, sales = [], []
    if missing:
        problems.append('thiếu key Remote Config bắt buộc: ' + ', '.join(missing))
        sales.append(f'chưa có {len(missing)} cấu hình điều khiển từ xa bắt buộc (' + ', '.join(missing) + ')')
    if consent_missing:
        problems.append('không thấy module consent (GDPR/UMP) và không thấy event consent nào')
        sales.append('chưa tích hợp hộp thoại xin đồng ý quảng cáo (consent/GDPR)')
    if problems and not conclusive:
        actual['not_found'] = missing
        return {'status': 'UNKNOWN', 'reason': 'decompile_gaps', 'expected': expected, 'actual': actual, 'evidence': evidence,
                'reasoning': 'Kết luận: ' + '; '.join(problems) + ', nhưng ' + str(profile['decompile_gap_files'])
                             + ' file code của app giải mã lỗi nên chưa thể coi là thiếu. Cần dev kiểm tra các file này.',
                'marketing_summary': 'Chưa xác nhận được cấu hình điều khiển từ xa / consent vì một phần code không giải mã được, cần dev kiểm tra.'}
    if problems:
        actual['missing'] = missing
        fixes = []
        if missing:
            fixes.append('khai báo và đọc các key này như base (RemoteConfigUtils)')
        if consent_missing:
            fixes.append('tích hợp Module-Update-GDPR và ConsentHandler ở Splash như base')
        return {'status': 'FAIL', 'expected': expected, 'actual': actual, 'evidence': evidence,
                'reasoning': 'Kết luận: ' + '; '.join(problems) + '.\nCần sửa: ' + '; '.join(fixes) + '.',
                'marketing_summary': 'App ' + ' và '.join(sales) + '.'}
    note = ''
    if consent is not None and consent['missing_events'] and consent['events']:
        note = ' Ghi chú: chưa thấy event consent ' + ', '.join(consent['missing_events']) + ' (không tính là lỗi).'
    elif consent is not None and not consent['events']:
        note = ' Ghi chú: có module consent nhưng chưa thấy event tracking consent (không tính là lỗi).'
    return {'status': 'PASS', 'expected': expected, 'actual': actual, 'evidence': evidence,
            'reasoning': 'Kết luận: đủ key Remote Config bắt buộc' + (' và có module consent ('
                         + ', '.join(consent['modules'] or ['event consent']) + ')' if consent is not None else '')
                         + ' trong mã app.' + note,
            'marketing_summary': 'App có đủ cấu hình điều khiển từ xa bắt buộc' + (' và đã tích hợp consent' if consent is not None else '') + '.'}


def interstitial_interval(rule, facts, documents, workspace):
    """Interval between two interstitials set on the SDK config (ADS SCRIPTS default: 35s)."""
    expected = rule.params.get('seconds', 35)
    hits = _grep(workspace, facts, r'setIntervalInterstitialAd\(\s*(\d+)\s*\)')
    if hits is None:
        return {'status': 'UNKNOWN', 'reason': 'missing_fact', 'reasoning': 'Không có thư mục sources đã giải mã.'}
    if not hits and absence_is_conclusive(code_profile(workspace, app_roots(facts)), 'name'):
        return {'status': 'FAIL', 'expected': expected, 'actual': 'không có lệnh đặt khoảng cách',
                'reasoning': 'Kết luận: mã không bị làm rối nhưng không có lệnh setIntervalInterstitialAd.\nCần sửa: '
                             f'đặt khoảng cách giữa hai inter là {expected} giây khi khởi tạo SDK.',
                'marketing_summary': f'App chưa đặt khoảng cách giữa hai quảng cáo toàn màn hình (yêu cầu {expected} giây).'}
    if not hits:
        return {'status': 'UNKNOWN', 'expected': expected, 'reason': 'obfuscated',
                'reasoning': 'Không thấy lệnh đặt khoảng cách giữa hai inter (setIntervalInterstitialAd); tên hàm có thể đã bị làm rối nên cần dev kiểm tra.',
                'marketing_summary': 'Chưa tìm thấy cấu hình khoảng cách giữa hai quảng cáo toàn màn hình, cần dev kiểm tra.'}
    values = sorted({int(h[3].group(1)) for h in hits})
    evidence = [_evidence(h[0], h[1], h[2]) for h in hits[:5]]
    if values == [expected]:
        return {'status': 'PASS', 'expected': expected, 'actual': values, 'evidence': evidence,
                'reasoning': f'Kết luận: khoảng cách giữa hai inter là {expected} giây đúng yêu cầu.',
                'marketing_summary': f'Khoảng cách giữa hai quảng cáo toàn màn hình là {expected} giây, đúng yêu cầu.'}
    return {'status': 'FAIL', 'expected': expected, 'actual': values, 'evidence': evidence,
            'reasoning': f'Kết luận: khoảng cách giữa hai inter là {values} giây, yêu cầu {expected} giây.\n'
                         f'Cần sửa: setIntervalInterstitialAd({expected}).',
            'marketing_summary': f'Khoảng cách giữa hai quảng cáo toàn màn hình đang là {", ".join(map(str, values))} giây, '
                                 f'yêu cầu là {expected} giây.'}


def screen_class_names(rule, facts, documents, workspace):
    """The four first screens must be named as the guidance requires (checked in the manifest)."""
    screens = rule.params.get('screens', {})
    activities = (facts.get('manifest') or {}).get('activities') or []
    if not activities:
        return {'status': 'UNKNOWN', 'reason': 'missing_fact', 'reasoning': 'Không đọc được danh sách Activity trong manifest.'}
    names = {a['name'].rsplit('.', 1)[-1]: a for a in activities if isinstance(a, dict) and a.get('name')}
    missing, found = [], {}
    for label, accepted in screens.items():
        match = next((n for n in accepted if n in names), None)
        if match:
            found[label] = names[match]['name']
        else:
            missing.append(f"{label} (cần {' hoặc '.join(accepted)})")
    if missing:
        return {'status': 'FAIL', 'expected': screens, 'actual': {'found': found, 'missing': missing},
                'reasoning': 'Kết luận: tên màn hình chưa đúng quy định: ' + '; '.join(missing) + '.\n'
                             'Cần sửa: đặt tên class Activity đúng theo tài liệu hướng dẫn.',
                'marketing_summary': 'Có màn hình chưa đặt đúng tên theo quy định: ' + '; '.join(missing) + '.'}
    return {'status': 'PASS', 'expected': screens, 'actual': {'found': found},
            'reasoning': 'Kết luận: 4 màn đầu đặt tên đúng quy định.',
            'marketing_summary': '4 màn đầu (Splash, ngôn ngữ, Onboarding, Welcome) đã đặt tên đúng quy định.'}


DEMO_PUBLISHER = '3940256099942544'
# Google demo ad units by placement type (the first entry is the canonical one).
DEMO_UNITS = {
    'open': ['9257395921'], 'banner': ['6300978111', '9214589741'], 'interstitial': ['1033173712'],
    'reward': ['5224354917', '5354046379'], 'native': ['2247696110', '1044960115'],
}


def _placement_type(name):
    lowered = name.lower()
    if lowered.startswith(('open', 'app_open')):
        return 'open'
    for prefix, kind in (('banner', 'banner'), ('inter', 'interstitial'), ('reward', 'reward'), ('native', 'native')):
        if lowered.startswith(prefix):
            return kind
    return None


def _unit(ad_id):
    match = re.fullmatch(r'ca-app-pub-(\d+)/(\d+)', str(ad_id or '').strip())
    return (match.group(1), match.group(2)) if match else (None, None)


def debug_test_ids(rule, facts, documents, workspace):
    """ad_config_debug.json must use Google demo ad units; ad_config.json (release) must not."""
    debug_name = rule.params.get('debug_file', 'ad_config_debug.json')
    release_name = rule.params.get('release_file', 'ad_config.json')
    assets = facts.get('assets', {}).get('json', {})
    debug = assets.get(debug_name)
    if not isinstance(debug, dict):
        return {'status': 'UNKNOWN', 'reason': 'missing_fact',
                'reasoning': f'Không tìm thấy {debug_name} trong assets của APK.',
                'marketing_summary': 'Không tìm thấy file cấu hình quảng cáo bản debug trong app, cần dev kiểm tra.'}
    issues, evidence = [], []

    def locate(name, key):
        try:
            return _line_of(read_text(Path(workspace) / 'resources' / 'assets' / name), key)
        except (OSError, ValueError, TypeError):
            return 1, ''

    for key, value in debug.items():
        if not isinstance(value, dict) or 'id' not in value:
            continue
        publisher, unit = _unit(value.get('id'))
        kind = _placement_type(key)
        blank = not str(value.get('id') or '').strip()
        if blank and value.get('isEnable') is not True:
            continue  # unused placement with no ID is fine
        if blank:
            problem = 'Debug để trống ID dù đang bật, cần ID test của Google'
        elif publisher != DEMO_PUBLISHER:
            problem = 'Debug đang dùng ID thật, cần ID test của Google'
        elif kind and unit not in DEMO_UNITS[kind]:
            problem = 'ID test sai loại quảng cáo (cần ID test của loại ' + kind + ')'
        else:
            continue
        issues.append({'file': debug_name, 'placement': key, 'field': 'id', 'expected': 'ID test Google'
                       + (f' ({", ".join(DEMO_UNITS[kind])})' if kind else ''), 'actual': value.get('id'), 'problem': problem})
        line, excerpt = locate(debug_name, key)
        evidence.append(_evidence(f'resources/assets/{debug_name}', line, excerpt))
    release = assets.get(release_name)
    if isinstance(release, dict):
        for key, value in release.items():
            if isinstance(value, dict) and _unit(value.get('id'))[0] == DEMO_PUBLISHER:
                issues.append({'file': release_name, 'placement': key, 'field': 'id', 'expected': 'ID thật của đối tác',
                               'actual': value.get('id'), 'problem': 'Bản release đang dùng ID test'})
                line, excerpt = locate(release_name, key)
                evidence.append(_evidence(f'resources/assets/{release_name}', line, excerpt))
    expected = {'debug': 'ID test Google (ca-app-pub-3940256099942544/...)', 'release': 'ID thật, không phải ID test'}
    if not issues:
        return {'status': 'PASS', 'expected': expected, 'actual': {'files': [debug_name, release_name]},
                'reasoning': 'Kết luận: bản debug dùng toàn bộ ID test của Google đúng loại, bản release không dùng ID test.',
                'marketing_summary': 'Bản debug dùng ID quảng cáo test, không đụng tới ID thật.'}
    real = sorted({i['placement'] for i in issues if i['file'] == debug_name and i['problem'].startswith('Debug đang dùng ID thật')})
    blank = sorted({i['placement'] for i in issues if i['file'] == debug_name and 'để trống' in i['problem']})
    wrong = sorted({i['placement'] for i in issues if i['file'] == debug_name and 'sai loại' in i['problem']})
    leaked = sorted({i['placement'] for i in issues if i['file'] == release_name})
    parts = []
    if real:
        parts.append(f'{len(real)} vị trí ở bản debug dùng ID thật: ' + ', '.join(real))
    if blank:
        parts.append('bản debug để trống ID ở vị trí đang bật: ' + ', '.join(blank))
    if wrong:
        parts.append('ID test sai loại ở: ' + ', '.join(wrong))
    if leaked:
        parts.append('bản release dùng ID test ở: ' + ', '.join(leaked))
    plain = []
    if real:
        plain.append(f'Bản debug đang dùng ID quảng cáo thật ở {len(real)} vị trí, khi test có thể tạo lượt hiển thị/click ảo '
                     'và bị AdMob phạt tài khoản')
    if blank:
        plain.append(f'{len(blank)} vị trí đang bật nhưng bản debug để trống ID, sẽ không có quảng cáo test')
    if wrong:
        plain.append(f'{len(wrong)} vị trí dùng ID test nhầm loại quảng cáo')
    if leaked:
        plain.append(f'Bản release đang dùng ID test ở {len(leaked)} vị trí, sẽ không có doanh thu')
    return {'status': 'FAIL', 'expected': expected, 'actual': {'files': [debug_name, release_name], 'issues': issues},
            'evidence': evidence[:40],
            'reasoning': 'Kết luận: ' + '; '.join(parts) + '.\nCần sửa: dùng ID test Google đúng loại trong '
                         + debug_name + ' và ID thật trong ' + release_name + '.',
            'marketing_summary': '. '.join(plain) + '.'}


FIXED_ORIENTATIONS = {'portrait', 'reversePortrait', 'sensorPortrait', 'userPortrait', 'locked'}


def screen_orientation_lock(rule, facts, documents, workspace):
    """The first screens must block rotation (android:screenOrientation) so ads are not reloaded or re-laid out."""
    import xml.etree.ElementTree as ET
    screens = rule.params.get('screens', {})
    path = Path(workspace or '') / 'resources' / 'AndroidManifest.xml'
    try:
        text = read_text(path)
        root = ET.fromstring(text)
    except (OSError, ValueError, ET.ParseError):
        return {'status': 'UNKNOWN', 'reason': 'missing_fact', 'reasoning': 'Không đọc được AndroidManifest.xml đã giải mã.'}
    android = '{http://schemas.android.com/apk/res/android}'
    activities = {}
    for node in root.iter('activity'):
        name = node.get(android + 'name') or ''
        activities[name.rsplit('.', 1)[-1]] = node
    issues, evidence, found = [], [], {}
    for label, accepted in screens.items():
        match = next((n for n in accepted if n in activities), None)
        if not match:
            continue  # missing screens are reported by ADS_SCREEN_NAMES
        node = activities[match]
        orientation = node.get(android + 'screenOrientation')
        changes = node.get(android + 'configChanges') or ''
        found[label] = {'activity': match, 'screenOrientation': orientation}
        line = next((n for n, row in enumerate(text.splitlines(), 1) if f'{match}"' in row), 1)
        if orientation not in FIXED_ORIENTATIONS:
            issues.append({'file': 'AndroidManifest.xml', 'placement': label + ' (' + match + ')', 'field': 'screenOrientation',
                           'expected': 'portrait (khóa hướng màn hình)',
                           'actual': (orientation or 'không khai báo') + (' · tự xử lý xoay bằng configChanges' if 'orientation' in changes else '')})
            evidence.append(_evidence('resources/AndroidManifest.xml', line, next(
                (row.strip() for n, row in enumerate(text.splitlines(), 1) if n == line), '')))
    expected = {'screenOrientation': sorted(FIXED_ORIENTATIONS)}
    if not found:
        return {'status': 'UNKNOWN', 'reason': 'missing_fact', 'expected': expected,
                'reasoning': 'Không tìm thấy Activity của 4 màn đầu trong manifest.'}
    if not issues:
        return {'status': 'PASS', 'expected': expected, 'actual': found,
                'reasoning': 'Kết luận: cả 4 màn đầu đã khóa hướng màn hình (không xoay).',
                'marketing_summary': 'Các màn đầu đã chặn xoay màn hình, quảng cáo không bị tải lại khi xoay.'}
    names = ', '.join(i['placement'] for i in issues)
    return {'status': 'FAIL', 'expected': expected, 'actual': {'found': found, 'issues': issues}, 'evidence': evidence,
            'reasoning': f'Kết luận: chưa chặn xoay màn hình ở: {names}.\nCần sửa: thêm android:screenOrientation="portrait" cho các Activity này trong manifest.',
            'marketing_summary': f'{len(issues)} màn đầu chưa chặn xoay màn hình ({names}); khi người dùng xoay máy, màn bị dựng lại '
                                 'và quảng cáo có thể bị tải lại, hiển thị lỗi hoặc tính lượt hiển thị sai.'}


def mediation_adapters(rule, facts, documents, workspace):
    """Each mediation network needs both the AdMob adapter and the network SDK (idea from KOG APK Tester).

    Adapter classes keep their names (AdMob instantiates them by class name), so they are reliable
    markers. An adapter without its SDK never fills; an SDK without an adapter may be a direct
    integration, so it is only flagged for review.
    """
    sources = Path(workspace or '') / 'sources'
    if not sources.is_dir():
        return {'status': 'UNKNOWN', 'reason': 'missing_fact', 'reasoning': 'Không có mã đã giải mã để kiểm mediation.'}

    def present(paths):
        for item in paths:
            target = sources / item
            if target.is_dir() and any(target.rglob('*.java')):
                return item
            if target.with_suffix('.java').is_file():
                return item + '.java'
        return None

    networks = rule.params.get('networks', {})
    status, ready, adapter_only, sdk_only = {}, [], [], []
    for key, spec in networks.items():
        adapter = present(spec.get('adapter', []))
        sdk = present(spec.get('sdk', []))
        name = spec.get('name', key)
        status[name] = {'adapter': adapter, 'sdk': sdk}
        if adapter and sdk:
            ready.append(name)
        elif adapter:
            adapter_only.append(name)
        elif sdk:
            sdk_only.append(name)
    expected = {'rule': 'mỗi mạng mediation có cả adapter AdMob và SDK của mạng'}
    actual = {'ready': ready, 'adapter_without_sdk': adapter_only, 'sdk_without_adapter': sdk_only, 'networks': status}
    if not (ready or adapter_only or sdk_only):
        return {'status': 'SKIPPED', 'reason': 'not_applicable', 'expected': expected, 'actual': actual,
                'reasoning': 'Không thấy adapter hay SDK mediation nào: app chỉ dùng AdMob, không áp dụng.',
                'marketing_summary': 'App không dùng mạng mediation (chỉ AdMob).'}
    evidence = [_evidence('sources/' + status[n]['adapter'], 1, 'adapter ' + n)
                for n in adapter_only if status[n]['adapter'] and status[n]['adapter'].endswith('.java')]
    profile = code_profile(workspace, app_roots(facts))
    if adapter_only and absence_is_conclusive(profile, 'name'):
        names = ', '.join(adapter_only)
        return {'status': 'FAIL', 'expected': expected, 'actual': actual, 'evidence': evidence,
                'reasoning': f'Kết luận: có adapter nhưng thiếu SDK của mạng: {names}.\n'
                             'Cần sửa: thêm dependency SDK tương ứng (đúng phiên bản adapter yêu cầu).',
                'marketing_summary': f'Mạng {names} đã gắn adapter nhưng thiếu SDK, nên sẽ không bao giờ trả quảng cáo qua mạng này.'}
    if adapter_only or sdk_only:
        parts = []
        if adapter_only:
            parts.append('có adapter nhưng không thấy SDK (mã bị làm rối, chưa chắc thiếu): ' + ', '.join(adapter_only))
        if sdk_only:
            parts.append('có SDK nhưng không có adapter AdMob (có thể tích hợp trực tiếp, cần dev xác nhận): ' + ', '.join(sdk_only))
        return {'status': 'UNKNOWN', 'reason': 'needs_review', 'expected': expected, 'actual': actual, 'evidence': evidence,
                'reasoning': 'Cần xem lại: ' + '; '.join(parts) + '.',
                'marketing_summary': 'Cấu hình mediation có điểm cần dev xác nhận: ' + '; '.join(parts) + '.'}
    return {'status': 'PASS', 'expected': expected, 'actual': actual,
            'reasoning': 'Kết luận: mọi mạng mediation đều đủ adapter và SDK: ' + ', '.join(ready) + '.',
            'marketing_summary': 'Các mạng mediation (' + ', '.join(ready) + ') đã đủ adapter và SDK.'}


LIBRARY_DIRS = ('androidx/', 'android/', 'kotlin/', 'kotlinx/', 'com/google/', 'com/facebook/', 'org/')


def _app_grep(workspace, pattern, limit=20):
    """Like _grep but skips well-known library packages (androidx itself builds shortcuts, etc.)."""
    sources = Path(workspace or '') / 'sources'
    if not sources.is_dir():
        return None
    regex, hits = re.compile(pattern), []
    for path in sorted(sources.rglob('*.java')):
        relative = path.relative_to(sources).as_posix()
        if relative.startswith(LIBRARY_DIRS):
            continue
        try:
            for number, line in enumerate(read_text(path).splitlines(), 1):
                match = regex.search(line)
                if match:
                    hits.append(('sources/' + relative, number, line.strip()[:300], match))
                    if len(hits) >= limit:
                        return hits
        except OSError:
            continue
    return hits


def splash_ads_notice(rule, facts, documents, workspace):
    """Splash must tell users the action may show ads. Resources are not obfuscated, so the text
    found (or not) in strings/layouts is conclusive."""
    pattern = re.compile(rule.params.get('pattern', r'(?i)\b(?:may|can|might)\s+contains?\s+ads?\b'))
    res = Path(workspace or '') / 'resources' / 'res'
    if not res.is_dir():
        return {'status': 'UNKNOWN', 'reason': 'missing_fact', 'reasoning': 'Không có thư mục resources đã giải mã.'}
    evidence = []
    for path in sorted(res.glob('values*/strings.xml')) + sorted(res.glob('layout*/*.xml')):
        try:
            for number, line in enumerate(read_text(path).splitlines(), 1):
                if pattern.search(line):
                    evidence.append(_evidence(path.relative_to(workspace).as_posix(), number, line.strip()[:300]))
                    break
        except OSError:
            continue
        if len(evidence) >= 3:
            break
    if not evidence:
        for file, line, text, _ in _app_grep(workspace, pattern.pattern, limit=1) or []:
            evidence.append(_evidence(file, line, text))
    expected = 'Chữ "This action may contain(s) ads" ở màn Splash'
    if evidence:
        text = re.search(r'>([^<]+)<', evidence[0]['excerpt'])
        shown = text.group(1).strip() if text else evidence[0]['excerpt']
        note = '' if re.search(r'(?i)may\s+contain', shown) else ' Ghi chú: khác câu mẫu "may contain ads", tester xem lại nếu cần đúng chữ.'
        return {'status': 'PASS', 'expected': expected, 'actual': shown, 'evidence': evidence,
                'reasoning': f'Kết luận: app có chữ báo quảng cáo "{shown}".' + note,
                'marketing_summary': f'Màn Splash có chữ báo quảng cáo "{shown}".'}
    return {'status': 'FAIL', 'expected': expected, 'actual': 'không tìm thấy',
            'reasoning': 'Kết luận: không thấy chữ "may contain(s) ads" trong strings, layout hay mã của app.\n'
                         'Cần sửa: thêm dòng "This action may contain ads" dưới thanh tiến trình ở Splash.',
            'marketing_summary': 'Màn Splash chưa có chữ "This action may contain ads".'}


def language_done_delay(rule, facts, documents, workspace):
    """Default delay before the Language Done button (information only, never a defect)."""
    key = rule.params.get('key', 'time_delay_show_language_done_button')
    hits = _app_grep(workspace, r'(?i)' + re.escape(key) + r'"?\)?\s*[,=]\s*(?:Long\.valueOf\()?(\d{3,5})L?\b', limit=10)
    if hits is None:
        return {'status': 'UNKNOWN', 'reason': 'missing_fact', 'reasoning': 'Không có thư mục sources đã giải mã.'}
    values = sorted({int(h[3].group(1)) for h in hits})
    evidence = [_evidence(h[0], h[1], h[2]) for h in hits[:3]]
    if not values:
        return {'status': 'SKIPPED', 'reason': 'not_found', 'actual': 'không xác định',
                'reasoning': 'Thông tin: không đọc được thời gian delay mặc định của nút Done từ mã (có thể lấy hoàn toàn '
                             'từ Remote Config). Không tính là lỗi.',
                'marketing_summary': 'Chưa xác định được thời gian chờ nút Done ở màn ngôn ngữ (chỉ để tham khảo).'}
    shown = ', '.join(f'{v / 1000:g} giây' for v in values).replace('.', ',')
    return {'status': 'PASS', 'actual': {'milliseconds': values}, 'evidence': evidence,
            'reasoning': f'Thông tin: nút Done ở màn Language hiện sau {shown} (giá trị mặc định trong mã, Remote Config '
                         'có thể đổi). Không bắt buộc giá trị cố định.',
            'marketing_summary': f'Nút Done ở màn chọn ngôn ngữ hiện sau {shown} (mặc định, chỉ để tham khảo).'}


UNINSTALL_WORD = re.compile(r'(?i)uninstall')
# One <shortcut> element (not the <shortcuts> root). JADX puts a newline right after the tag
# name, so the element is matched with \b and DOTALL instead of a literal "<shortcut ".
SHORTCUT_ELEMENT = re.compile(r'<shortcut\b(?!s)[^>]*?(?:/>|>.*?</shortcut>)', re.S)
SHORTCUT_BUILDER = r'ShortcutInfo(?:Compat)?[.$]Builder\('
BUILDER_WINDOW = 8  # id/label/icon of a builder are set on the same chained statement


def _uninstall_shortcuts(workspace):
    """Every shortcut the app declares, as (evidence, is_uninstall).

    Static ones come from res/xml (resource text is not obfuscated); dynamic ones from
    ShortcutInfo(Compat).Builder calls in the app's own code. A shortcut is the Uninstall one
    when its own declaration (id, label, icon or intent extra) mentions "uninstall".
    """
    found = []
    res = Path(workspace) / 'resources' / 'res'
    for path in sorted(res.glob('xml*/*.xml')) if res.is_dir() else []:
        try:
            text = read_text(path)
        except (OSError, ValueError):
            continue
        lines = text.splitlines()
        for element in SHORTCUT_ELEMENT.finditer(text):
            word = UNINSTALL_WORD.search(element.group(0))
            offset = element.start() + (word.start() if word else 0)
            line = text.count('\n', 0, offset) + 1
            found.append((_evidence(path.relative_to(workspace).as_posix(), line, lines[line - 1].strip()[:300]), bool(word)))
    for file, line, _, _ in _app_grep(workspace, SHORTCUT_BUILDER, limit=50) or []:
        try:
            lines = read_text(Path(workspace) / file).splitlines()
        except (OSError, ValueError):
            continue
        window = range(line, min(len(lines), line + BUILDER_WINDOW) + 1)
        # Stop at the next builder so one shortcut never borrows another one's label.
        end = next((n for n in window if n > line and re.search(SHORTCUT_BUILDER, lines[n - 1])), None)
        hit = next((n for n in window if (end is None or n < end) and UNINSTALL_WORD.search(lines[n - 1])), None)
        number = hit or line
        found.append((_evidence(file, number, lines[number - 1].strip()[:300]), hit is not None))
    return found


def uninstall_setup(rule, facts, documents, workspace):
    """Uninstall widget shortcut + Confirm Uninstall and Survey screens + their native slots.

    Manifest activity names, resource XML and string literals survive R8, so screens and static
    shortcuts are decided here. A shortcut built by renamed code may be invisible: when the
    Uninstall shortcut is not found in obfuscated code the verdict is UNKNOWN, not FAIL. Button
    navigation inside the screens needs the AI and is not checked here.
    """
    activities = [a['name'] for a in (facts.get('manifest') or {}).get('activities') or []
                  if isinstance(a, dict) and a.get('name')]
    if not activities:
        return {'status': 'UNKNOWN', 'reason': 'missing_fact', 'reasoning': 'Không đọc được danh sách Activity trong manifest.'}
    short = [n.rsplit('.', 1)[-1] for n in activities]
    survey = [n for n in short if re.search(r'(?i)survey|feedback', n)]
    confirm = [n for n in short if re.search(r'(?i)uninstall', n) and n not in survey]
    if not (Path(workspace or '') / 'sources').is_dir():
        return {'status': 'UNKNOWN', 'reason': 'missing_fact', 'reasoning': 'Không có thư mục sources đã giải mã.'}
    shortcuts = _uninstall_shortcuts(workspace)
    evidence = [item for item, is_uninstall in shortcuts if is_uninstall][:3]
    other_shortcuts = len(shortcuts) - len(evidence)
    slots = sorted({h[3].group(1) for h in _app_grep(workspace, r'"(native_[a-z0-9_]*(?:uninstall|survey)[a-z0-9_]*)"', limit=50) or []})
    assets = (facts.get('assets') or {}).get('json') or {}
    for config in assets.values():
        if isinstance(config, dict):
            slots += [k for k in config if re.fullmatch(r'native_[a-z0-9_]*(?:uninstall|survey)[a-z0-9_]*', k) and k not in slots]
    slots = sorted(set(slots))
    actual = {'shortcut': bool(evidence), 'confirm_screen': confirm, 'survey_screen': survey, 'native_slots': slots}
    expected = {'shortcut': 'Uninstall trên widget khi nhấn giữ icon', 'screens': ['Confirm Uninstall', 'Survey'],
                'native_slots': 'native cho từng màn (vd. native_uninstall / native_confirm_uninstall, native_survey)'}
    profile = code_profile(workspace, app_roots(facts))
    shortcut_conclusive = bool(evidence) or absence_is_conclusive(profile, 'name')
    others = f' (app có {other_shortcuts} shortcut khác nhưng không phải Uninstall)' if other_shortcuts else ''
    problems = []
    if not evidence and shortcut_conclusive:
        problems.append('không có shortcut Uninstall (shortcuts.xml hoặc ShortcutInfo.Builder)' + others)
    if not confirm:
        problems.append('không có màn Confirm Uninstall trong manifest')
    if not survey:
        problems.append('không có màn Survey trong manifest')
    slot_note = ('Vị trí native: ' + ', '.join(slots) + '.') if slots else 'Chưa thấy vị trí native cho màn Uninstall/Survey.'
    if not problems and not evidence:
        return {'status': 'UNKNOWN', 'reason': 'obfuscated', 'expected': expected, 'actual': actual,
                'reasoning': f'Có màn Confirm Uninstall ({", ".join(confirm)}) và Survey ({", ".join(survey)}) nhưng không '
                             f'thấy shortcut Uninstall trong shortcuts.xml hay ShortcutInfo.Builder{others}; mã bị làm rối '
                             f'({limits_note(profile)}) nên shortcut có thể được tạo bằng lớp đã đổi tên. {slot_note}',
                'marketing_summary': 'Có màn xác nhận gỡ và màn khảo sát; chưa xác định được shortcut Uninstall, cần dev kiểm tra.'}
    if problems:
        return {'status': 'FAIL', 'expected': expected, 'actual': actual, 'evidence': evidence,
                'reasoning': 'Kết luận: luồng Uninstall chưa đủ: ' + '; '.join(problems) + '. ' + slot_note
                             + '\nCần sửa: làm luồng Uninstall như base (ShortcutManager, ConfirmUninstallActivity, SurveyActivity).',
                'marketing_summary': 'Luồng gỡ app (Uninstall) chưa đủ: ' + '; '.join(problems) + '.'}
    return {'status': 'PASS', 'expected': expected, 'actual': actual, 'evidence': evidence,
            'reasoning': f'Kết luận: có shortcut Uninstall, màn Confirm Uninstall ({", ".join(confirm)}) và Survey '
                         f'({", ".join(survey)}). {slot_note} Điều hướng các nút trong hai màn chưa được kiểm.',
            'marketing_summary': 'App có đủ shortcut Uninstall, màn xác nhận gỡ và màn khảo sát. ' + slot_note}


CUSTOM_CHECKS = {'mediation_adapters': mediation_adapters, 'screen_orientation_lock': screen_orientation_lock, 'debug_test_ids': debug_test_ids, 'ad_config_flags': ad_config_flags, 'language_dev_toggle': language_dev_toggle,
                 'remote_config_keys': remote_config_keys, 'interstitial_interval': interstitial_interval,
                 'screen_class_names': screen_class_names, 'splash_ads_notice': splash_ads_notice,
                 'language_done_delay': language_done_delay, 'uninstall_setup': uninstall_setup}
