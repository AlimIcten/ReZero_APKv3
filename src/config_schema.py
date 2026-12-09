"""Persistent configuration validation; errors identify fields, never values."""
import math

from .exceptions import ConfigValidationError


def object_value(value, name):
    if not isinstance(value, dict):
        raise ConfigValidationError(f"{name}: JSON nesnesi olmalı")
    return dict(value)


def integer_value(value, name, minimum=0, maximum=None):
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ConfigValidationError(f"{name}: tam sayı olmalı")
    try:
        result = int(value)
    except ValueError:
        raise ConfigValidationError(f"{name}: tam sayı olmalı") from None
    if (minimum is not None and result < minimum) or (maximum is not None and result > maximum):
        bounds = f"{minimum}–{maximum}" if maximum is not None else f"en az {minimum}"
        raise ConfigValidationError(f"{name}: {bounds} aralığında olmalı")
    return result


def number_value(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ConfigValidationError(f"{name}: sonlu, negatif olmayan sayı olmalı")
    try:
        result = float(value)
    except (ValueError, OverflowError):
        raise ConfigValidationError(f"{name}: sonlu, negatif olmayan sayı olmalı") from None
    if not math.isfinite(result) or result < 0:
        raise ConfigValidationError(f"{name}: sonlu, negatif olmayan sayı olmalı")
    return result


def text_value(value, name):
    if not isinstance(value, str) or not value.strip() or '\x00' in value:
        raise ConfigValidationError(f"{name}: boş olmayan metin olmalı")
    return value.strip()


def boolean_value(value, name):
    if type(value) is not bool:
        raise ConfigValidationError(f"{name}: true veya false olmalı")
    return value


_MODEL_NAME_RE = None


def _valid_model_name(value, name):
    global _MODEL_NAME_RE
    if _MODEL_NAME_RE is None:
        import re
        _MODEL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
    cleaned = text_value(value, name)
    if not _MODEL_NAME_RE.match(cleaned):
        raise ConfigValidationError(f"{name}: geçersiz model adı")
    return cleaned


def model_list(value, name):
    if not isinstance(value, list) or not value:
        raise ConfigValidationError(f"{name}: boş olmayan model listesi olmalı")
    return list(dict.fromkeys(_valid_model_name(item, name) for item in value))


def normalize_budget_fields(value, name, *, per_key=False):
    data = object_value(value, name)
    if 'daily_limit' in data:
        data['daily_limit'] = integer_value(data['daily_limit'], f'{name}.daily_limit', minimum=1)
    for field in ('model_daily_limits', 'key_daily_limits') if per_key else ('model_daily_limits',):
        if field not in data:
            continue
        limits = object_value(data[field], f'{name}.{field}')
        normalized = {}
        for identity, limit in limits.items():
            clean = (str(integer_value(identity, f'{name}.{field}.slot', minimum=1))
                     if field == 'key_daily_limits' else text_value(identity, f'{name}.{field}.model'))
            if clean in normalized:
                raise ConfigValidationError(f'{name}.{field}: yinelenen bütçe kimliği')
            normalized[clean] = integer_value(limit, f'{name}.{field}.limit', minimum=1)
        data[field] = normalized
    return data


def _choice_value(allowed):
    def _validate(value, name):
        cleaned = text_value(value, name).lower()
        if cleaned not in allowed:
            raise ConfigValidationError(f"{name}: geçersiz seçenek")
        return cleaned
    return _validate


def _optional_positive_int(value, name):
    if value is None:
        return None
    return integer_value(value, name, minimum=1)


def normalize_settings(value):
    data = object_value(value, 'user_settings')
    validators = {
        'rpm': lambda value, name: integer_value(value, name, 1, 120),
        'delay_between_requests': number_value,
        'update_check_interval_hours': integer_value,
        'last_active_arc': integer_value,
        'last_update_check_ts': integer_value,
        'battery_popup_dismissed': boolean_value,
        'ui_selected_source': _choice_value({'wct', 'syosetu'}),
        'ui_translate_arc': lambda value, name: integer_value(value, name, minimum=1),
        'ui_toc_source': _choice_value({'wct', 'syosetu'}),
        'ui_toc_arc': lambda value, name: integer_value(value, name, minimum=1),
        'ui_toc_filter': _choice_value({'all', 'done', 'pending'}),
        'ui_gallery_arc': lambda value, name: integer_value(value, name, minimum=1),
        'ui_gallery_volume': _optional_positive_int,
        'ui_library_filter': _choice_value({'all', 'completed', 'incomplete', 'omnibus'}),
        'ui_glossary_filter': _choice_value({'all', 'custom', 'base'}),
        'ui_reader_font_size': lambda value, name: integer_value(value, name, minimum=12, maximum=24),
        'ui_theme': _choice_value({'emilia', 'rem', 'beatrice', 'subaru'}),
        'ui_reader_theme': _choice_value({'same', 'emilia', 'rem', 'beatrice', 'subaru'}),
    }
    for key, validate in validators.items():
        if key in data:
            data[key] = validate(data[key], f'user_settings.{key}')
    return data


def normalize_config(value):
    data = object_value(value, 'config')
    schemas = {
        'source_settings': {
            'default_source': text_value, 'auto_fallback': boolean_value,
            'wct_base_url': text_value,
        },
        'rate_limit': {
            'rpm': lambda value, name: integer_value(value, name, 1, 120),
            'delay_between_requests': number_value,
        },
        'scraping': {
            'base_url': text_value, 'delay_between_pages': number_value,
            'user_agent': text_value,
            'max_retries': lambda value, name: integer_value(value, name, 1),
        },
        'output': {key: text_value for key in ('epub_dir', 'checkpoint_dir', 'log_dir')},
        'glossary': {
            'enabled': boolean_value, 'path': text_value,
            'preserve_honorifics': boolean_value,
        },
    }
    for section, schema in schemas.items():
        if section not in data:
            continue
        values = object_value(data[section], section)
        for key, validate in schema.items():
            if key in values:
                values[key] = validate(values[key], f'{section}.{key}')
        data[section] = values
    source = data.get('source_settings', {})
    if 'default_source' in source:
        source['default_source'] = source['default_source'].lower()
        if source['default_source'] not in {'wct', 'syosetu'}:
            raise ConfigValidationError('source_settings.default_source: wct veya syosetu olmalı')
    for key in ('models', 'api_models'):
        if key in data:
            data[key] = model_list(data[key], key)
    if 'api_budgets' in data:
        data['api_budgets'] = normalize_budget_fields(data['api_budgets'], 'api_budgets', per_key=True)
    if 'api_keys' in data:
        if not isinstance(data['api_keys'], list):
            raise ConfigValidationError('api_keys: liste olmalı')
        entries = []
        for index, entry in enumerate(data['api_keys']):
            name = f'api_keys[{index}]'
            entry = object_value(entry, name)
            entry['key'] = text_value(entry.get('key'), f'{name}.key')
            if 'models' in entry:
                entry['models'] = model_list(entry['models'], f'{name}.models')
            entries.append(normalize_budget_fields(entry, name))
        data['api_keys'] = entries
    return data
