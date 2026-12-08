"""CSV profiling uses explicit rules and counts affected rows, including overlaps."""
import csv
import io
import math
from datetime import date

DEFAULT_RULES = {
    "humidity": {"description": "Влажность воздуха", "unit": "%", "min": 0, "max": 100},
    "temperature": {"description": "Температура воздуха", "unit": "°C", "min": -100, "max": 100},
    "temp_air": {"description": "Температура воздуха", "unit": "°C", "min": -100, "max": 100},
    "pm25": {"description": "Концентрация PM2.5", "unit": "мкг/м³", "min": 0},
}

# UCI Air Quality: concentrations and sensor responses are different quantities.
# Bounds are technical validation rules, not health thresholds.
for _name, _description, _unit in [
    ("co_mg_m3", "Концентрация CO, эталонный анализатор", "мг/м³"),
    ("benzene_ug_m3", "Концентрация бензола, эталонный анализатор", "мкг/м³"),
    ("nmhc_ug_m3", "Неметановые углеводороды, эталонный анализатор", "мкг/м³"),
    ("nox_ppb", "Оксиды азота, эталонный анализатор", "ppb"),
    ("no2_ug_m3", "Диоксид азота, эталонный анализатор", "мкг/м³"),
    ("absolute_humidity", "Абсолютная влажность, единица в карточке UCI не указана", ""),
    ("source_row", "Номер строки исходного CSV UCI", "строка"),
]:
    DEFAULT_RULES[_name] = dict(description=_description, unit=_unit, min=0)
for _name in ("sensor_co", "sensor_nmhc", "sensor_nox", "sensor_no2", "sensor_o3"):
    DEFAULT_RULES[_name] = dict(description="Отклик датчика UCI " + _name, unit="", min=0)
DEFAULT_RULES["date"] = dict(description="Дата наблюдения", unit="YYYY-MM-DD")
DEFAULT_RULES["time"] = dict(description="Время наблюдения; часовой пояс не указан", unit="HH:MM:SS")


def profile_csv(data, dataset, rules=None):
    text = None
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None or "\x00" in text:
        raise ValueError("CSV должен быть текстовым файлом UTF-8 или Windows-1251.")
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    header = next(reader, None)
    if not header or any(not name.strip() for name in header) or len(set(header)) != len(header):
        raise ValueError("У CSV должны быть непустые уникальные заголовки.")
    if len(header) > 200:
        raise ValueError("Допустимо не более 200 столбцов.")
    columns = []
    for name in header:
        rule = (rules or {}).get(name, DEFAULT_RULES.get(name.casefold(), {}))
        columns.append(dict(name=name, description=rule.get("description", ""), unit=rule.get("unit", ""),
                            required=bool(rule.get("required", True)), min=rule.get("min"), max=rule.get("max")))
    counts = dict(rows=0, missing=0, invalid=0, anomaly=0, contradiction=0, affected=0)
    examples, preview = [], []
    for number, row in enumerate(reader, 2):
        if not row:
            continue
        counts["rows"] += 1
        flags = set()
        if len(row) != len(header):
            flags.add("invalid")
        for column, value in zip(columns, row):
            value = value.strip()
            if column["required"] and not value:
                flags.add("missing")
            if not value:
                continue
            if column["min"] is not None or column["max"] is not None:
                try:
                    numeric = float(value.replace(",", "."))
                    if not math.isfinite(numeric):
                        flags.add("invalid")
                    elif ((column["min"] is not None and numeric < column["min"])
                          or (column["max"] is not None and numeric > column["max"])):
                        flags.add("anomaly")
                except ValueError:
                    flags.add("invalid")
            if column["name"].casefold() in ("date", "дата"):
                try:
                    observed = date.fromisoformat(value[:10])
                    if ((dataset.start_date and observed < dataset.start_date)
                            or (dataset.end_date and observed > dataset.end_date)):
                        flags.add("contradiction")
                except ValueError:
                    flags.add("invalid")
        if len(row) < len(header):
            flags.add("missing")
        for flag in flags:
            counts[flag] += 1
        counts["affected"] += bool(flags)
        if flags and len(examples) < 20:
            examples.append({"line": number, "problems": ", ".join(sorted(flags))})
        if len(preview) < 5:
            preview.append(row[:200])
    return {"columns": columns, "preview": preview, "counts": counts, "examples": examples,
            "encoding": encoding, "delimiter": dialect.delimiter, "verified": True}


def build_profile(data, filename, dataset, rules=None):
    if filename.lower().endswith(".csv"):
        return profile_csv(data, dataset, rules)
    return {"columns": [], "preview": [], "counts": {}, "examples": [], "verified": False}
