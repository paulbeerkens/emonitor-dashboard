"""Weekly dashboard email: static, embedded PNG charts and accessible text."""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from html import escape
from math import atan2, pi
import struct
import zlib

GREEN = (83, 163, 45)
ORANGE = (239, 155, 46)
COLORS = [(77,159,48), (242,160,47), (44,138,140), (76,109,189), (173,111,177), (181,191,76), (223,114,102), (104,150,111)]


def _png(width, height, pixels):
  def chunk(kind, content):
    return struct.pack('!I', len(content)) + kind + content + struct.pack('!I', zlib.crc32(kind + content) & 0xffffffff)
  raw = b''.join(b'\0' + bytes(pixels[y * width * 3:(y + 1) * width * 3]) for y in range(height))
  return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('!IIBBBBB', width, height, 8, 2, 0, 0, 0)) + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b'')


# A small bitmap font keeps labels in the same PNG as the grid for email clients.
_DIGITS = {
  '0': ('111','101','101','101','111'), '1': ('010','110','010','010','111'),
  '2': ('111','001','111','100','111'), '3': ('111','001','111','001','111'),
  '4': ('101','101','111','001','001'), '5': ('111','100','111','001','111'),
  '6': ('111','100','111','101','111'), '7': ('111','001','010','010','010'),
  '8': ('111','101','111','101','111'), '9': ('111','101','111','001','111'),
  '-': ('000','000','111','000','000'), '.': ('000','000','000','000','010'),
}


def _chart_canvas(values, width, height):
  pixels = bytearray([255] * width * height * 3)
  def rect(x0, y0, x1, y1, rgb):
    for y in range(max(0, y0), min(height, y1)):
      for x in range(max(0, x0), min(width, x1)):
        i = (y * width + x) * 3
        pixels[i:i+3] = bytes(rgb)
  present = [float(v) for v in values if v is not None]
  low = min([0] + present)
  high = max([0] + present)
  if high == low:
    high = low + 1
  def y(value):
    return 25 + round((high - value) / (high - low) * 140)
  for i in range(5):
    value = high - (high-low)*i/4
    yy = 25 + i*35
    rect(72, yy, width, yy+1, (227,236,224))
    label = f'{value:.1f}'
    if label == '-0.0': label = '0.0'
    x0 = 68 - len(label)*8
    for index, char in enumerate(label):
      for dy, line in enumerate(_DIGITS[char]):
        for dx, dot in enumerate(line):
          if dot == '1': rect(x0+index*8+dx*2, yy-5+dy*2, x0+index*8+dx*2+2, yy-5+dy*2+2, (95,118,105))
  return pixels, rect, y


def bars(values, color=GREEN, width=720, height=180):
  pixels, rect, y = _chart_canvas(values, width, height)
  plot_width = width - 72
  count = max(len(values), 1)
  for index, value in enumerate(values):
    if value is None: continue
    x0 = 72 + int(index * plot_width / count) + (2 if count < 30 else 0)
    x1 = max(x0 + 1, 72 + int((index + 1) * plot_width / count) - (2 if count < 30 else 0))
    rect(x0, min(y(0), y(value)), x1, max(y(0), y(value)), color)
  return _png(width, height, pixels)


def price_chart(days, width=720, height=180):
  values = [value for day in days for value in day]
  pixels, rect, y = _chart_canvas(values, width, height)
  for i, day in enumerate(days):
    if not day: continue
    x = 72 + round((i+.5)*(width-72)/7)
    avg = sum(day)/len(day)
    rect(x-3, y(max(day)), x+4, y(min(day))+1, (52,139,153))
    rect(x-17, y(avg)-4, x+18, y(avg)+5, (35,104,119))
  return _png(width, height, pixels)


def donut(values, width=280):
  pixels = bytearray([255] * width * width * 3)
  total = sum(max(0, v) for v in values)
  boundaries = []
  running = 0
  for value in values:
    running += max(0, value) / total if total else 0
    boundaries.append(running)
  for y in range(width):
    for x in range(width):
      dx, dy = x-width/2, y-width/2
      radius = (dx*dx + dy*dy)**.5
      if 70 <= radius <= 125 and total:
        angle = (atan2(dy, dx) + pi/2) % (2*pi) / (2*pi)
        idx = next((i for i, bound in enumerate(boundaries) if angle < bound), len(boundaries)-1)
        p = (y*width+x)*3
        pixels[p:p+3] = bytes(COLORS[idx % len(COLORS)])
  return _png(width, width, pixels)


def render(start, end, rows, addon, prices=None):
  zone = end.tzinfo
  bounds = [end - timedelta(days=i) for i in range(7, -1, -1)]
  weeks = [end - timedelta(weeks=i) for i in range(14, -1, -1)]
  utc = timezone.utc
  seconds = lambda a, b: (b.astimezone(utc) - a.astimezone(utc)).total_seconds()
  def contains(t, a, b): return a.astimezone(utc) <= t < b.astimezone(utc)
  days = [dict(main=0., solar=0., main_seen=False, solar_seen=False, cost=0., priced=False, unpriced=False, prices=[]) for _ in range(7)]
  week_solar = [0.] * 14
  week_solar_seen = [False] * 14
  week_main_seconds = [0.] * 2
  circuits = {}
  previous_circuits = {}
  def add_circuit(target, row, energy):
    c = target.setdefault(row['id'], dict(name=row['name'], energy=0., cost=0., priced=False, unpriced=False))
    c['energy'] += energy
    if row['market_price'] is None:
      c['unpriced'] = True
    else:
      c['cost'] += energy * (float(row['market_price']) + addon) / 100
      c['priced'] = True
  current = []
  for row in rows:
    t = datetime.fromisoformat(row['period_start']).astimezone(utc)
    finish = datetime.fromisoformat(row['period_end']).astimezone(utc)
    name, kind = row['name'], row['name'].casefold()
    energy, measured = float(row['energy_wh'])/1000, float(row['measured_seconds'])
    for i in range(14):
      if contains(t, weeks[i], weeks[i+1]) and finish <= weeks[i+1].astimezone(utc):
        if kind == 'solar panels': week_solar[i] += energy; week_solar_seen[i] = True
        break
    for i in range(2):
      if kind == 'main power' and contains(t, end-timedelta(weeks=2-i), end-timedelta(weeks=1-i)):
        week_main_seconds[i] += measured
    if kind not in {'main power', 'solar panels'} and contains(t, start - timedelta(days=7), start) and finish <= start.astimezone(utc):
      add_circuit(previous_circuits, row, energy)
    if not contains(t, start, end) or finish > end.astimezone(utc): continue
    current.append(row)
    idx = next((i for i in range(7) if contains(t, bounds[i], bounds[i+1])), None)
    if idx is None: continue
    day = days[idx]
    if kind == 'main power':
      day['main'] += energy; day['main_seen'] = True
      if row['market_price'] is not None:
        price = float(row['market_price'])
        day['cost'] += energy*(price+addon)/100; day['priced'] = True
      else: day['unpriced'] = True
    elif kind == 'solar panels':
      day['solar'] += energy; day['solar_seen'] = True
    else:
      add_circuit(circuits, row, energy)
  if prices is None:
    prices = [dict(period_start=r['period_start'], price=r['market_price']) for r in current
              if r['name'].casefold() == 'main power' and r['market_price'] is not None]
  price_end = end.replace(hour=0, minute=0, second=0, microsecond=0)
  price_dates = [(price_end - timedelta(days=7-i)).date() for i in range(7)]
  price_daily = [[] for _ in range(7)]
  for item in prices:
    t = datetime.fromisoformat(item['period_start']).astimezone(zone)
    if t.date() in price_dates:
      price_daily[price_dates.index(t.date())].append(float(item['price']))
  ranked = sorted(circuits.items(), key=lambda item: item[1]['energy'], reverse=True)
  max_circuit = max((c['energy'] for _, c in ranked), default=1) or 1
  circuit_total = sum(max(0, c['energy']) for _,c in ranked)
  main = sum(d['main'] for d in days); solar = sum(d['solar'] for d in days)
  main_seen = any(d['main_seen'] for d in days); solar_seen = any(d['solar_seen'] for d in days)
  priced = any(d['priced'] for d in days); unpriced = any(d['unpriced'] for d in days)
  cost = sum(d['cost'] for d in days)
  labels = [f"{bounds[i]:%a %b %d}–{bounds[i+1]:%a %b %d}" for i in range(7)]
  values = lambda key, seen: [d[key] if d[seen] else None for d in days]
  selected_rows = sorted([r for r in current if r['name'].casefold() == 'main power'], key=lambda r:r['period_start'])
  top_circuits = ranked[:20]
  top_circuit_total = sum(max(0, c['energy']) for _, c in top_circuits)
  # Fixed half-hour slots preserve gaps and the true weekly time axis, including DST transitions.
  slots = int(seconds(start,end) // 1800)
  slot_values = [None] * slots
  for row in selected_rows:
    offset = int((datetime.fromisoformat(row['period_start']).astimezone(utc) - start.astimezone(utc)).total_seconds() // 1800)
    if 0 <= offset < slots:
      if row['measured_seconds']:
        slot_values[offset] = (slot_values[offset] or 0) + float(row['energy_wh']) * 3600 / float(row['measured_seconds'])
  selected_days = [0.] * 7; selected_seen = [False] * 7
  for row in selected_rows:
    t = datetime.fromisoformat(row['period_start']).astimezone(utc)
    for i in range(7):
      if contains(t,bounds[i],bounds[i+1]): selected_days[i] += float(row['energy_wh'])/1000; selected_seen[i]=True; break
  images = {'solar-days':bars(values('solar','solar_seen'),ORANGE), 'solar-weeks':bars([v if seen else None for v,seen in zip(week_solar,week_solar_seen)],ORANGE),
            'donut':donut([c['energy'] for _,c in top_circuits]), 'circuit-power':bars(slot_values),
            'circuit-daily':bars([v if s else None for v,s in zip(selected_days,selected_seen)]),
            'price-days':price_chart(price_daily)}
  def image(cid, alt, vals=None):
    return f'<img src="cid:{cid}" alt="{escape(alt, quote=True)}" title="{escape(alt, quote=True)}" width="100%" style="display:block;width:100%;height:auto;max-width:720px">'
  def section(title, kicker, body): return f'<tr><td style="padding:10px 0"><table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:white;border:1px solid #d7e8cc;border-radius:20px"><tr><td style="padding:22px"><p style="font-size:11px;letter-spacing:1.5px;color:#60a83b;font-weight:bold;margin:0 0 7px">{kicker}</p><h2 style="font-size:21px;margin:0 0 14px">{title}</h2>{body}</td></tr></table></td></tr>'
  def dates(vals=None): return '<table width="90%" align="right" style="table-layout:fixed;font-size:10px;color:#718377"><tr>'+''.join(f'<td align="center">{bounds[i]:%a}<br>{bounds[i]:%b %d}'+(f'<br>{vals[i]:.1f}' if vals and vals[i] is not None else '')+'</td>' for i in range(7))+'</tr></table>'
  def stat(label,value): return f'<td style="padding:14px;background:#edf6df;border-radius:12px"><span style="font-size:11px;color:#60776a">{label}</span><br><b style="font-size:21px">{value}</b></td>'
  def val(value, seen): return f'{value:.2f} kWh' if seen else 'Unavailable'
  period=f'{start:%b %d, %Y %I:%M %p %Z} – {end:%b %d, %Y %I:%M %p %Z}'
  coststr=(f'${cost:.2f}'+(' (partial)' if unpriced else '')) if priced else 'Unavailable'
  intro=f'<tr><td style="padding:24px 10px 12px"><p style="color:#60a83b;letter-spacing:2px;font-size:12px;font-weight:bold">EMONITOR · HOME ENERGY</p><h1 style="font-size:32px;margin:8px 0">Your week in energy</h1><p style="color:#60776a">{escape(period)}</p><table role="presentation" width="100%" cellspacing="0" style="border-radius:18px;overflow:hidden"><tr><td width="34%" style="padding:24px;background:#f79012;color:white"><small>Main Power</small><br><b style="font-size:30px">{val(main,main_seen)}</b><br><small>Recorded this week</small></td><td width="33%" style="padding:24px;background:white"><small>Solar production</small><br><b style="font-size:30px;color:#f09c1b">{val(solar,solar_seen)}</b><br><small>Recorded this week</small></td><td width="33%" style="padding:24px;background:#e5f5fa"><small>Estimated variable cost</small><br><b style="font-size:30px">{coststr}</b><br><small>Excludes fixed charges</small></td></tr></table></td></tr>'
  top=''
  for _,c in ranked[:5]:
    top+=f'<td valign="top" style="padding:8px;width:20%;background:#f2f8ed;border-radius:10px"><span style="font-size:12px">{escape(c["name"])}</span><br><b>{c["energy"]:.1f} kWh</b><div style="height:6px;background:#dcebd5;margin-top:10px"><div style="height:6px;width:{max(0,min(100,c["energy"]/max_circuit*100)):.0f}%;background:#62b03b"></div></div></td>'
  top=section('Top five circuits','PAST SEVEN DAYS',f'<table width="100%" cellspacing="4"><tr>{top or "<td>No circuit data available.</td>"}</tr></table>')
  comparison='Unavailable'
  if week_solar_seen[-1] and week_solar_seen[-2]:
    diff=week_solar[-1]-week_solar[-2]
    comparison=f'This week {week_solar[-1]:.2f} kWh · Previous week {week_solar[-2]:.2f} kWh · Change {diff:+.2f} kWh' + (f' ({diff/week_solar[-2]*100:+.1f}%)' if week_solar[-2] else ' (percentage unavailable)')
  best=max((i for i,x in enumerate(week_solar_seen) if x), key=lambda i:week_solar[i], default=None)
  best_text=f'{week_solar[best]:.2f} kWh · week ending {weeks[best+1]:%b %d}' if best is not None else 'Unavailable'
  solar_left = image('solar-days','Solar production by reporting day',values('solar','solar_seen')) + dates(values('solar','solar_seen')) + '<p style="font-size:11px;color:#60766a">kWh per reporting day</p>' + f'<p style="font-size:13px;color:#60766a">{comparison}</p>'
  solar_right = image('solar-weeks','Solar production by reporting week',[v if seen else None for v,seen in zip(week_solar,week_solar_seen)]) + f'<p style="font-size:13px;color:#60766a">Oldest ← 14 weeks → Latest<br><b>Best recorded week shown:</b> {best_text}</p>'
  def solar_card(kicker, title, body):
    return f'<td width="50%" valign="top" style="background:white;border:1px solid #d7e8cc;border-radius:20px;padding:22px"><p style="font-size:11px;letter-spacing:1.5px;color:#60a83b;font-weight:bold;margin:0 0 7px">{kicker}</p><h2 style="font-size:21px;margin:0 0 14px">{title}</h2>{body}</td>'
  solar_pair = '<tr><td><table role="presentation" width="100%" cellspacing="8" style="table-layout:fixed"><tr>' + solar_card('PAST WEEK', 'Solar production', solar_left) + solar_card('LAST 14 REPORTING WEEKS', 'Solar production history', solar_right) + '</tr></table></td></tr>'
  def legend_cell(index, item):
    _, c = item
    color = COLORS[index % len(COLORS)]
    share = max(0, c['energy']) / top_circuit_total * 100 if top_circuit_total else 0
    return f'<td style="padding:6px 4px;font-size:12px"><span style="color:rgb{color}">●</span> {escape(c["name"])}<br><span style="color:#60766a">{c["energy"]:.2f} kWh · {share:.1f}%</span></td>'
  legend = ''
  for i in range(0, len(top_circuits), 2):
    legend += '<tr>' + legend_cell(i, top_circuits[i]) + (legend_cell(i+1, top_circuits[i+1]) if i+1 < len(top_circuits) else '<td></td>') + '</tr>'
  share=section('Where the circuits used energy','PAST SEVEN DAYS',f'<table width="100%"><tr><td width="38%">{image("donut","Donut chart of top 20 branch-circuit energy shares")}</td><td><table width="100%" style="font-size:13px">{legend or "<tr><td>No circuit data available.</td></tr>"}</table><p style="font-size:11px;color:#60766a">Top 20 circuits; percentages are shares of these circuits.</p></td></tr></table>')
  selected_name = "Main Power"
  half=section(f'{selected_name} · half-hour power','CIRCUIT POWER HISTORY · PAST WEEK',image('circuit-power','Half-hour average watts for Main Power',slot_values)+dates()+f'<p style="font-size:12px;color:#60776a">Graph scale: 0–{max((v for v in slot_values if v is not None), default=0):.0f} W</p>'+'<p style="font-size:12px;color:#60776a">Each bar is the measured average power for one half-hour; gaps represent missing data. Main Power represents total measured usage.</p>')
  daily_section=section(f'{selected_name} · daily energy use','PAST SEVEN DAYS',image('circuit-daily','Daily energy for Main Power',[v if seen else None for v,seen in zip(selected_days,selected_seen)])+dates([v if seen else None for v,seen in zip(selected_days,selected_seen)])+'<p style="font-size:11px;color:#60776a">kWh per reporting day</p>')
  def ranking_table(entries, total):
    table = ''.join(
      f'<tr><td style="padding:5px 3px;border-bottom:1px solid #e6efe2">{i+1}. {escape(c["name"])}</td>'
      f'<td align="right" style="white-space:nowrap">{c["energy"]:.1f} kWh</td>'
      f'<td align="right" style="white-space:nowrap">{(f"${c.get('cost'):.2f}" + ("*" if c["unpriced"] else "")) if c["priced"] else "—"}</td>'
      f'<td align="right">{(max(0,c["energy"])/total*100 if total else 0):.1f}%</td></tr>'
      for i, (_, c) in enumerate(entries[:20])
    )
    return ('<table width="100%" style="font-size:11px;border-collapse:collapse">'
            '<tr style="color:#60776a"><th align="left">Circuit</th><th align="right">Energy</th>'
            '<th align="right">Variable cost</th><th align="right">Share</th></tr>' +
            (table or '<tr><td colspan="4" style="padding:10px">No circuit data available.</td></tr>') + '</table>')
  previous_ranked = sorted(previous_circuits.items(), key=lambda item: item[1]['energy'], reverse=True)
  previous_total = sum(max(0, c['energy']) for _, c in previous_ranked)
  ranking_columns = (f'<table role="presentation" width="100%" style="table-layout:fixed" cellspacing="0"><tr>'
                     f'<td width="50%" valign="top" style="padding-right:8px"><h3 style="font-size:15px">This week</h3>'
                     f'{ranking_table(ranked, circuit_total)}</td>'
                     f'<td width="50%" valign="top" style="padding-left:8px"><h3 style="font-size:15px">Last week</h3>'
                     f'{ranking_table(previous_ranked, previous_total)}</td></tr></table>'
                     f'<p style="font-size:11px;color:#60766a">* Partial cost: some price data is missing. '
                     f'Shares use each week’s total branch-circuit energy.</p>')
  top20 = section('Top 20 circuits by energy', 'WEEKLY COMPARISON', ranking_columns)
  prices=[p for day in price_daily for p in day]
  price_stats=f'Min {min(prices):.2f} ¢ · Average {sum(prices)/len(prices):.2f} ¢ · Max {max(prices):.2f} ¢ / kWh' if prices else 'Price data unavailable'
  price_rows=''.join(f'<tr><td style="padding:5px">{price_dates[i]:%a %b %d}</td><td align="right">{min(day):.2f} / {sum(day)/len(day):.2f} / {max(day):.2f}</td></tr>' for i,day in enumerate(price_daily) if day)
  prices_section=section('ComEd real-time prices','WEEKLY MARKET PRICE · CENTS/KWH',f'<p><b>{price_stats}</b></p>'+image('price-days','Daily minimum, average, and maximum ComEd market price',prices)+('<table width="90%" align="right" style="table-layout:fixed;font-size:10px;color:#718377"><tr>'+''.join(f'<td align="center">{d:%a}<br>{d:%b %d}</td>' for d in price_dates)+'</tr></table>')+f'<p style="font-size:12px;color:#60776a">Seven completed local calendar days, midnight to midnight. Each line shows the daily minimum and maximum half-hour price, with the dark mark at the average; excluding delivery charges. Prices are independent of monitor readings.</p><table width="100%" style="font-size:12px">{price_rows}</table>')
  quality=[]
  for i,label in enumerate(['Previous week','This week']):
    a,b=end-timedelta(weeks=2-i),end-timedelta(weeks=1-i)
    duration=seconds(a,b); measured=min(duration,week_main_seconds[i]); coverage=measured/duration*100 if duration else 0
    quality.append(f'<td style="padding:14px;background:#edf6df;border-radius:12px"><small>{label}</small><br><b>{max(0,duration-measured)/60:.0f} min missing</b><br><span style="font-size:12px">{coverage:.1f}% coverage</span></td>')
  quality_section=section('Missing readings','DATA QUALITY · MAIN POWER',f'<table width="100%" cellspacing="6"><tr>{"".join(quality)}</tr></table>')
  note=f'All graphs use completed periods fully within each reporting window. Days and weeks end at the report time. Missing readings are not estimated. Costs use matching half-hour ComEd prices plus {addon:g} ¢/kWh and exclude fixed charges; partial means some prices are missing. Solar comparisons and rankings reflect recorded data and may be incomplete.'
  html=f'<!doctype html><html><body style="margin:0;background:#edf6dc;font-family:Arial,sans-serif;color:#17342a"><table role="presentation" width="100%"><tr><td align="center"><table role="presentation" width="100%" style="max-width:1000px">{intro}{top}{solar_pair}{share}{half}{daily_section}{top20}{prices_section}{quality_section}<tr><td style="padding:20px;font-size:12px;color:#60766b">{escape(note)}</td></tr></table></td></tr></table></body></html>'
  text=f'EMonitor weekly energy report\n{period}\nMain Power: {val(main,main_seen)}\nSolar: {val(solar,solar_seen)}\nEstimated variable cost: {coststr}\n\nTop circuits:\n'+'\n'.join(f'{c["name"]}: {c["energy"]:.2f} kWh' for _,c in ranked[:20])+'\n\nLast week top circuits:\n'+'\n'.join(f'{c["name"]}: {c["energy"]:.2f} kWh' for _,c in previous_ranked[:20])+f'\n\nSolar: {comparison}\nComEd: {price_stats}\n\n{note}'
  if not current: text += '\nNo completed energy periods were recorded.'
  return text, html, images
