#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Export verified Qianchuan result JSON to a Feishu-importable XLSX.

pip install openpyxl
python export_feishu.py
python export_feishu.py --input result.json --output report.xlsx

This script formats existing query results; it does not call advertising or
Feishu APIs and requires no credentials.
"""
import argparse
from datetime import datetime
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.table import Table, TableStyleInfo

HERE = Path(__file__).resolve().parent
COLUMNS = [
    ('rank', '排名'), ('account', '账号'), ('name', '素材名'),
    ('created', '创建时间'), ('impressions', '整体展现次数'),
    ('clicks', '整体点击次数'), ('ctr', '整体点击率'),
    ('cvr', '整体转化率'), ('cost', '整体消耗(元)'),
    ('roi', '整体支付ROI'), ('gmv', '整体成交金额(元)'),
    ('material_id', '素材ID'), ('status', '查询状态'),
]
METRICS = ('impressions', 'clicks', 'ctr', 'cvr', 'cost', 'roi', 'gmv')


def numeric(value, key):
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f'{key}: boolean is not a valid metric')
    try:
        n = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f'{key}: invalid numeric value') from exc
    if not n.is_finite() or n < 0:
        raise ValueError(f'{key}: expected finite nonnegative number')
    if key in ('impressions', 'clicks') and n != n.to_integral_value():
        raise ValueError(f'{key}: expected integer')
    return n


def validate(source):
    rows = source.get('all_materials')
    if not isinstance(rows, list) or not rows:
        raise ValueError('all_materials must be a nonempty list')
    seen = set()
    prepared = []
    for original in rows:
        row = dict(original)
        for key in ('account', 'account_id', 'material_id', 'name', 'created', 'status'):
            if not isinstance(row.get(key), str) or not row[key].strip():
                raise ValueError(f'Missing string field: {key}')
        identity = (row['account_id'], row['material_id'])
        if identity in seen:
            raise ValueError(f'Duplicate account/material: {identity}')
        seen.add(identity)
        row['_date'] = datetime.fromisoformat(row['created'])
        row['_numbers'] = {k: numeric(row.get(k), k) for k in METRICS}
        if any(v is not None for v in row['_numbers'].values()) and not all(
                v is not None for v in row['_numbers'].values()):
            raise ValueError(f'Partial metrics: {identity}')
        prepared.append(row)
    ranked = sorted(
        (r for r in prepared if r['_numbers']['gmv'] is not None),
        key=lambda r: (-r['_numbers']['gmv'], -r['_numbers']['cost'], r['material_id']),
    )
    return prepared, ranked[:10]


def text_cell(cell, value):
    # IDs remain text; material names cannot become spreadsheet formulas.
    cell.value = value
    cell.data_type = 's'


def data_sheet(wb, title, rows, table_name):
    ws = wb.create_sheet(title)
    ws.append([title for _, title in COLUMNS])
    for index, row in enumerate(rows, 1):
        line = index + 1
        for col, (key, _) in enumerate(COLUMNS, 1):
            cell = ws.cell(line, col)
            if key == 'rank':
                cell.value = index
            elif key == 'created':
                cell.value = row['_date']
                cell.number_format = 'yyyy-mm-dd hh:mm:ss'
            elif key in METRICS:
                value = row['_numbers'][key]
                if value is not None:
                    cell.value = int(value) if key in ('impressions', 'clicks') else float(
                        value / 100 if key in ('ctr', 'cvr') else value)
                cell.number_format = ('0.00%' if key in ('ctr', 'cvr') else
                                      '#,##0' if key in ('impressions', 'clicks') else '#,##0.00')
            else:
                text_cell(cell, row[key])
            cell.alignment = Alignment(vertical='center', wrap_text=(key in ('name', 'status')))
            cell.font = Font(name='等线', size=11, color='087E72' if key == 'gmv' else '26323A')
            cell.fill = PatternFill('solid', fgColor='F8FBFD' if index % 2 else 'E6F0F7')
        ws.row_dimensions[line].height = 44
    for cell in ws[1]:
        cell.font = Font(name='等线', size=11, bold=True, color='26323A')
        cell.fill = PatternFill('solid', fgColor='E6E9EE')
        cell.alignment = Alignment(vertical='center', wrap_text=True)
    ws.row_dimensions[1].height = 32
    widths = [8, 18, 75, 24, 18, 18, 16, 16, 19, 18, 22, 25, 24]
    from openpyxl.utils import get_column_letter
    for col, width in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.freeze_panes = 'D2'
    ws.sheet_view.showGridLines = False
    ws.auto_filter.ref = f'A1:M{max(1, len(rows) + 1)}'
    if rows:
        table = Table(displayName=table_name, ref=ws.auto_filter.ref)
        table.tableStyleInfo = TableStyleInfo(name='TableStyleLight9', showRowStripes=True)
        ws.add_table(table)
    return ws


def export(input_file, output_file):
    source = json.loads(input_file.read_text(encoding='utf-8'))
    rows, top = validate(source)
    wb = Workbook()
    wb.remove(wb.active)
    data_sheet(wb, '上周前十', top, 'WeeklyTop10')
    data_sheet(wb, '全部素材', rows, 'AllMaterials')
    missing = sum(r['_numbers']['gmv'] is None for r in rows)
    ws = wb.create_sheet('查询说明')
    notes = [
        ('项目', '内容'),
        ('统计周期', source.get('period', '未提供')),
        ('查询来源', source.get('source', '未提供')),
        ('素材范围', '见数据源说明：以飞书登记名单匹配的素材为范围。'),
        ('账号', '直播账号：1799551556946955；lj-推商品：1822285412789258'),
        ('上传条数', len(rows)),
        ('有指标条数', len(rows) - missing),
        ('未返回报表行', missing),
        ('榜单状态', '已返回指标中的暂列前十' if missing else '已查询素材前十'),
        ('排序', '整体成交金额降序；同金额按消耗降序、素材ID稳定排序。'),
        ('日期口径', '创建时间是千川上传时间；素材文件名里的日期不作为筛选依据。'),
        ('缺失值', '未返回的指标为空白；已查得0仍为数值0。请结合查询状态筛选。'),
        ('百分比', 'JSON的百分数值转换为Excel比例值，例：5.14写入0.0514并显示5.14%。'),
        ('成交与ROI', '保留平台整体成交金额（含券）和整体支付ROI，未改成实付金额或利润。'),
        ('跨账号', '同一素材在不同账号分别列示；账户内按素材ID查询汇总。'),
        ('综合前十', '本文件只交付本次周榜；尚未建立并核验历周候选池，不生成综合榜。'),
        ('来源文件', input_file.name),
        ('官方字段', 'https://github.com/oceanengine/ad_open_sdk_go/blob/master/models/model_qianchuan_uni_promotion_ad_material_get_v1_0_response_data_ad_material_infos_inner_stats_info.go'),
        ('脚本边界', '仅把已有真实查询结果导出XLSX，不联网取数、不导入飞书、不发布群消息。'),
    ]
    for row in notes:
        ws.append(row)
    ws.column_dimensions['A'].width = 22
    ws.column_dimensions['B'].width = 110
    ws.freeze_panes = 'B2'
    for row in ws:
        for cell in row:
            cell.alignment = Alignment(vertical='center', wrap_text=True)
            cell.font = Font(name='等线', size=11, color='26323A')
        ws.row_dimensions[row[0].row].height = 40
    for cell in ws[1]:
        cell.fill = PatternFill('solid', fgColor='E6E9EE')
        cell.font = Font(name='等线', size=11, bold=True)
    output_file.parent.mkdir(parents=True, exist_ok=True)
    wb.save(output_file)
    # Read back the actual file to verify typed values, blanks and completeness.
    check = load_workbook(output_file)
    assert check.sheetnames == ['上周前十', '全部素材', '查询说明']
    assert check['全部素材'].max_row == len(rows) + 1
    assert check['上周前十'].max_row == len(top) + 1
    for i, row in enumerate(rows, 2):
        sheet = check['全部素材']
        assert sheet.cell(i, 12).value == row['material_id']
        assert sheet.cell(i, 12).data_type == 's'
        assert isinstance(sheet.cell(i, 4).value, datetime)
        if row['_numbers']['gmv'] is None:
            assert all(sheet.cell(i, col).value is None for col in range(5, 12))
        else:
            assert abs(sheet.cell(i, 7).value - float(row['_numbers']['ctr'] / 100)) < 1e-12
            assert sheet.cell(i, 11).value == float(row['_numbers']['gmv'])
    print(f'已导出并回读核验：{output_file.resolve()}')
    print(f'素材{len(rows)}条；有指标{len(rows)-missing}条；未返回{missing}条；周榜{len(top)}条。')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, default=HERE / 'result.json')
    parser.add_argument('--output', type=Path, default=HERE / '千川素材周报_飞书导入版.xlsx')
    args = parser.parse_args()
    export(args.input, args.output)
