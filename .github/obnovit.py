"""Читает свежий «Обзор ставок по ипотеке в банках» СПРОСИ.ДОМ.РФ и обновляет rates.json.

Нижняя — первый крупный банк в списке «Минимальные ставки», верхняя — средневзвешенная
по вторичке. Любое сомнение → rates.json не трогаем, пишем trevoga.txt (решение Елены:
старые ставки лучше неверных; квиз сам спрячет цифры, когда ставкам больше 35 дней).
Запуск без аргументов; --proverka ФАЙЛ.html — только разобрать сохранённую страницу.
"""
import datetime as dt, html, json, os, re, sys, urllib.request

BASE = 'https://xn--h1alcedd.xn--d1aqf.xn--p1ai/news/obzor-stavok-po-ipoteke-v-bankakh-na-%d-%s-%d-goda/'
MES = ['yanvarya', 'fevralya', 'marta', 'aprelya', 'maya', 'iyunya', 'iyulya', 'avgusta',
       'sentyabrya', 'oktyabrya', 'noyabrya', 'dekabrya']
MES_RU = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа',
          'сентября', 'октября', 'ноября', 'декабря']
# Крупные банки (по подстроке в нижнем регистре). Мелкие региональные в нижнюю не берём.
KRUPNYE = ['сбер', 'втб', 'альфа', 'т-банк', 'т‑банк', 'тинькофф', 'газпромбанк', 'дом.рф', 'совкомбанк',
           'россельхозбанк', 'псб', 'промсвязьбанк', 'райффайзен', 'мкб', 'московский кредитный',
           'росбанк', 'уралсиб', 'санкт-петербург', 'ак барс', 'почта банк']
MAX_SKACHOK = 3.0


def tekst(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                                               'AppleWebKit/537.36 Chrome/128 Safari/537.36'})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return r.read().decode('utf-8', 'replace')
    except Exception as e:
        print('не открылось:', url, '-', repr(e)[:200])
        return None


def chistyy(h):
    h = re.sub(r'<script[\s\S]*?</script>|<style[\s\S]*?</style>', ' ', h)
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', h)))


def num(s):
    return float(s.replace(',', '.'))


def razobrat(t):
    """-> dict или строка с причиной, почему разобрать нельзя."""
    m = re.search(r'Обзор ставок по ипотеке в банках на (\d{1,2}) (\w+) (\d{4}) года', t)
    if not m or m.group(2) not in MES_RU:
        return 'не нашёл заголовок «Обзор ставок … на <дата> года»'
    date = dt.date(int(m.group(3)), MES_RU.index(m.group(2)) + 1, int(m.group(1)))
    # вторичка: сначала блок «Средневзвешенные ставки: … вторичный рынок — 18,46%» (так с осени 2026),
    # запасной — «18,67% на вторичном» (16.09.2026). 16.12.2026 запасной ловил ставку Сбербанка
    # («18,4% на вторичном рынке») вместо средневзвешенной 18,46% — поэтому порядок именно такой.
    h = re.search(r'вторичный рынок\s*—\s*(\d{1,2}(?:,\d{1,2})?)\s*%', t) or re.search(r'(\d{1,2},\d{1,2})\s*% на вторичном', t)
    if not h:
        return 'не нашёл средневзвешенную ставку по вторичке'
    r = {'high': num(h.group(1)), 'date': date.isoformat(), 'low': None, 'lowBank': None, 'spisok': []}
    # рефинансирование — для ипотечного монитора (квизы эти поля не читают)
    r.update(refi_razdel(t))
    # Заголовок списка: «Минимальные ставки:» (до осени 2026) или «Наиболее низкие ставки на покупку
    # квартиры:» (так минимум с 09.12.2026). Конец — «Максимальные …» / «Наиболее высокие …».
    # Из-за смены слов робот с осени считал, что списка нет («только картинка»), и держал 16,9%.
    m = re.search(r'(?:[Мм]инимальные|[Нн]аиболее низкие) ставки[^:.]{0,40}:', t)
    j = -1
    if m:
        k = re.search(r'Максимальные ставки|[Нн]аиболее высокие ставки', t[m.end():])
        j = m.end() + k.start() if k else -1
    if not m or j < 0:
        return r   # списка в тексте нет (16.09.2026 он был только картинкой) — нижняя останется прежней
    spisok = re.findall(r'([^—%:]+?)\s+—\s+(\d{1,2}(?:,\d{1,2})?)\s*%', t[m.end():j])
    r['spisok'] = [(b.strip(), num(v)) for b, v in spisok]
    if not r['spisok']:
        return 'список минимальных ставок есть, но в новом формате — не разобрал'
    krup = [(b, v) for b, v in r['spisok'] if any(k in b.lower() for k in KRUPNYE)]
    if not krup:
        return 'в минимальных ставках нет ни одного крупного банка: ' + '; '.join('%s — %s%%' % (b, fmt(v)) for b, v in r['spisok'])
    r['low'], r['lowBank'] = krup[0][1], krup[0][0]
    return r


N = r'(\d{1,2}(?:,\d{1,2})?)\s*%'


def statya(t):
    """Только текст самой статьи, без меню и соседних новостей (в них бывают чужие ставки)."""
    i = t.find('Обзор ставок по ипотеке в банках на')
    i = t.find('Обзор ставок по ипотеке в банках на', i + 10) if i >= 0 else -1
    if i < 0:
        return t
    j = t.find('Читайте также', i)
    return t[i:j if j > 0 else i + 12000]


def refi_razdel(t):
    """Средняя ставка рефинансирования, лучшее предложение и следующие три (без названий банков).
    Формулировки ДОМ.РФ меняются каждую неделю, поэтому несколько вариантов. «Не изменилась» — refiSame."""
    s = statya(t)
    r = {'refi': None, 'refiMin': None, 'refiTop': [], 'refiSame': False}
    for p in (r'Средневзвешенная ставка по рефинансированию[^%]{0,40}?' + N, r'рынке рефинансирования средневзвешенная ставка[^%]{0,20}?' + N,
              r'по рефинансированию\s*—\s*' + N, r'рефинансирование\s*—\s*' + N):
        m = re.search(p, s)
        if m:
            r['refi'] = num(m.group(1)); break
    if r['refi'] is None and re.search(r'рефинансир[^.]{0,80}(не изменилась|прежнем уровне)|(не изменилась|прежнем уровне)[^.]{0,60}рефинансир', s):
        r['refiSame'] = True
    b = s.find('Какие ставки действуют по рефинансированию')
    if b >= 0:
        bl = s[b:b + 900]
        m = re.search(r'Самое низкое[^%]{0,90}?' + N, bl)
        if m:
            r['refiMin'] = num(m.group(1))
            rest = bl[m.end():m.end() + 260].split('В отдельных')[0].split('Банк Кубань')[0]
            r['refiTop'] = [num(x) for x in re.findall(N, rest)][:3]
    return r


def fmt(v):
    return (('%.2f' % v).rstrip('0').rstrip('.')).replace('.', ',')


def trevoga(sreda, prichina, nashel, url):
    kl = 'Неделя обзора: %s\nПричина: %s\n' % (sreda.strftime('%d.%m.%Y'), prichina)
    try:
        if open('trevoga.txt', encoding='utf-8').read().startswith(kl):
            print('тревога уже отправлена на этой неделе:', prichina)
            return
    except FileNotFoundError:
        pass
    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=3))).strftime('%d.%m.%Y %H:%M мск')
    open('trevoga.txt', 'w', encoding='utf-8').write(kl + 'Нашёл: %s\nИсточник: %s\nПроверено: %s\n'
                                                      % (nashel, url or 'не найден', now))
    print('ТРЕВОГА:', prichina)


def main():
    if len(sys.argv) == 3 and sys.argv[1] == '--proverka':
        print(razobrat(chistyy(open(sys.argv[2], encoding='utf-8').read())))
        return
    segodnya = (dt.datetime.utcnow() + dt.timedelta(hours=3)).date()
    if os.environ.get('SEGODNYA'):   # только для проверок: подменить «сегодня»
        segodnya = dt.date.fromisoformat(os.environ['SEGODNYA'])
    sreda = segodnya - dt.timedelta(days=(segodnya.weekday() - 2) % 7)   # последняя среда ≤ сегодня
    tek = json.load(open('rates.json', encoding='utf-8'))
    if tek['date'] >= sreda.isoformat():
        print('уже обновлено на', tek['date']); return

    url = r = None
    for d in (sreda, sreda - dt.timedelta(days=1), sreda + dt.timedelta(days=1)):
        if d > segodnya:
            continue
        u = BASE % (d.day, MES[d.month - 1], d.year)
        h = tekst(u)
        if h and 'Обзор ставок по ипотеке в банках на' not in h:
            ttl = re.search(r'<title>([\s\S]{0,150}?)</title>', h)
            print('открылось, но не обзор:', u, len(h), 'байт, title:', ttl.group(1).strip() if ttl else '—')
        if h and 'Обзор ставок по ипотеке в банках на' in h:
            url, r = u, razobrat(chistyy(h))
            break
    if url is None:
        if segodnya == sreda:
            print('обзора на', sreda, 'пока нет — сегодня среда, попробую позже'); return
        return trevoga(sreda, 'обзор ДОМ.РФ за неделю не найден', 'ничего', None)
    if isinstance(r, str):
        return trevoga(sreda, 'статью не удалось разобрать — ' + r, 'страница открылась', url)

    note = ''
    if r['low'] is None:   # списка банков в тексте нет — нижнюю не выдумываем, держим прежнюю
        r['low'], r['lowBank'] = tek['low'], 'прежняя'
        note = ('Списка банков в тексте обзора нет (только картинка) — нижняя оставлена прежней, %s%%. '
                'Верхняя обновлена по обзору.' % fmt(tek['low']))
    nashel = 'нижняя %s%% (%s), верхняя %s%% (вторичка), на %s' % (fmt(r['low']), r['lowBank'], fmt(r['high']), r['date'])
    bad = []
    if not (5 < r['low'] < r['high'] < 35):
        bad.append('нужно 5 < нижняя < верхняя < 35')
    for k, nm in (('low', 'нижняя'), ('high', 'верхняя')):
        if abs(r[k] - tek[k]) > MAX_SKACHOK:
            bad.append('%s прыгнула на %s п.п. (было %s%%)' % (nm, fmt(abs(r[k] - tek[k])), fmt(tek[k])))
    if not (tek['date'] < r['date'] <= segodnya.isoformat()):
        bad.append('дата обзора %s не новее %s или в будущем' % (r['date'], tek['date']))
    if bad:
        return trevoga(sreda, 'проверка правдоподобия не пройдена: ' + '; '.join(bad), nashel, url)

    novye = {'low': r['low'], 'high': r['high'], 'date': r['date'], 'src': 'ДОМ.РФ'}
    if r['refi'] is None and r['refiSame'] and tek.get('refi'):
        r['refi'] = tek['refi']   # ДОМ.РФ: «ставка по рефинансированию не изменилась»
    if r['refi'] and (not 5 < r['refi'] < 35 or (tek.get('refi') and abs(r['refi'] - tek['refi']) > MAX_SKACHOK)):
        print('рефинансирование не прошло проверку, не пишу:', r['refi']); r['refi'] = None
    if r.get('refi'):
        novye['refi'] = r['refi']
    if r['refiMin'] and 5 < r['refiMin'] <= (r['refi'] or 35):
        novye['refiMin'] = r['refiMin']
        novye['refiTop'] = [v for v in r['refiTop'] if r['refiMin'] <= v < 35]
    # история средней ставки рефинансирования для графика монитора: последние 12 обзоров
    hist = [h for h in tek.get('refiHist', []) if h[0] < r['date']]
    if r.get('refi'):
        hist.append([r['date'], r['refi']])
    if hist:
        novye['refiHist'] = hist[-12:]
    open('rates.json', 'w', encoding='utf-8').write(json.dumps(novye, ensure_ascii=False, separators=(',', ':')) + '\n')
    if note:
        novye['note'] = note   # квизы лишнее поле не читают; отчёт покажет его Елене
        open('rates.json', 'w', encoding='utf-8').write(json.dumps(novye, ensure_ascii=False, separators=(',', ':')) + '\n')
    ist = dict({k: v for k, v in novye.items() if k != 'refiHist'}, lowBank=r['lowBank'], url=url, minimalnye=['%s — %s%%' % (b, fmt(v)) for b, v in r['spisok']])
    open('istoriya/%s.json' % r['date'], 'w', encoding='utf-8').write(json.dumps(ist, ensure_ascii=False, indent=1) + '\n')
    print('ОБНОВЛЕНО:', nashel)


if __name__ == '__main__':
    main()
