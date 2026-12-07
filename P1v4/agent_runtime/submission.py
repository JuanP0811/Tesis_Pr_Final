"""Opciones comunes y extracción estricta de entregas sin relajar el contrato."""
import hashlib
import json
import math
import re
from pathlib import Path, PureWindowsPath

from .diagnosis import parse_json, ValidationError, structure_issues, _validate, normalize_fields

DEFAULTS = dict(accept_text_submission=True, empty_args_retries=2,
                max_consecutive_failed_submissions=4, max_consecutive_no_progress=4,
                budget_warning_fraction=.25, strip_thought_from_history=True,
                ignore_unknown_fields=True, validation_error_max_chars=900,
                delivery_reserve_output_tokens=1500, delivery_attempts_reserved=2,
                dedupe_identical_calls=True, request_timeout_floor_seconds=0,
                request_timeout_cap_seconds=600)
PROMPTS = Path(__file__).resolve().parents[1] / 'prompts'
REQUIRED_PROMPTS = ('common', 'b1', 'rca', 'metrics', 'logs', 'traces', 'k8s',
                    'task', 'nudge', 'budget_warning')


def prompt_directory(prompts_dir=None):
    """Resolve an explicitly selected, complete prompt set inside agentes."""
    if prompts_dir is None:
        return PROMPTS
    if (not isinstance(prompts_dir, str) or not prompts_dir.strip()
            or Path(prompts_dir).is_absolute() or PureWindowsPath(prompts_dir).anchor
            or '..' in prompts_dir.replace('\\', '/').split('/')):
        raise ValueError('Configuración prompts_dir: se requiere ruta relativa sin .. ni rutas absolutas')
    root = Path(__file__).resolve().parents[1]
    directory = (root / prompts_dir).resolve()
    if not directory.is_relative_to(root):
        raise ValueError('Configuración prompts_dir: ruta fuera de agentes')
    if not directory.is_dir():
        raise ValueError('Configuración prompts_dir: directorio inexistente: ' + prompts_dir)
    for name in REQUIRED_PROMPTS:
        path = directory / (name + '.txt')
        if not path.resolve().is_relative_to(root):
            raise ValueError('Configuración prompts_dir: archivo fuera de agentes: ' + name + '.txt')
        if not path.is_file():
            raise ValueError('Configuración prompts_dir: falta archivo requerido: ' + name + '.txt')
    return directory


def settings(overrides=None):
    values = {**DEFAULTS, **(overrides or {})}
    if set(values) != set(DEFAULTS):
        raise ValueError('Opciones de entrega desconocidas')
    for key in ('accept_text_submission', 'strip_thought_from_history', 'ignore_unknown_fields', 'dedupe_identical_calls'):
        if type(values[key]) is not bool:
            raise ValueError('Opción booleana inválida: ' + key)
    for key in ('empty_args_retries', 'max_consecutive_failed_submissions', 'max_consecutive_no_progress', 'delivery_attempts_reserved'):
        if type(values[key]) is not int or values[key] < (0 if key == 'empty_args_retries' else 1):
            raise ValueError('Tope inválido: ' + key)
    fraction = values['budget_warning_fraction']
    floor = values['request_timeout_floor_seconds']
    if type(floor) not in (int, float) or not math.isfinite(floor) or floor < 0:
        raise ValueError('request_timeout_floor_seconds debe ser finito >= 0')
    cap = values['request_timeout_cap_seconds']
    if type(cap) not in (int, float) or not math.isfinite(cap) or cap < 0:
        raise ValueError('request_timeout_cap_seconds debe ser finito >= 0')
    if cap < floor:
        raise ValueError('request_timeout_cap_seconds debe ser >= request_timeout_floor_seconds')
    if type(values['delivery_reserve_output_tokens']) is not int or values['delivery_reserve_output_tokens'] < 0:
        raise ValueError('delivery_reserve_output_tokens debe ser entero >= 0')
    if type(values['validation_error_max_chars']) is not int or values['validation_error_max_chars'] < 256:
        raise ValueError('validation_error_max_chars debe ser un entero >= 256')
    if type(fraction) not in (int, float) or not math.isfinite(fraction) or not 0 <= fraction <= 1:
        raise ValueError('Fracción de aviso inválida')
    return values


def prompt(name, *, prompts_dir=None, **values):
    return (prompt_directory(prompts_dir) / (name + '.txt')).read_text(encoding='utf-8').format(**values)


def prompt_hashes(prompts_dir=None):
    directory = prompt_directory(prompts_dir)
    return {name: hashlib.sha256((directory / (name + '.txt')).read_bytes()).hexdigest()
            for name in ('task', 'nudge', 'budget_warning')}


def strip_thought(text):
    return re.sub(r'<\|channel>thought.*?(?:<channel\|>|\Z)', '', text, flags=re.DOTALL)


def text_submission(message, terminal):
    keys = {'ranking', 'missing_signals', 'confidence'} if terminal == 'submit_diagnosis' else {'observations', 'suspects', 'missing_signals'}
    candidates = []
    for text in (message.content, message.reasoning or ''):
        whole = re.sub(r'^```(?:json)?\s*|\s*```$', '', text.strip())
        try:
            # Una respuesta que es SOLO JSON es un intento, aunque su raíz sea
            # incorrecta o no tenga aún ninguna clave reconocible del contrato.
            json.loads(whole)
            candidates.append((len(whole), whole))
        except (ValueError, RecursionError):
            pass
        for match in re.finditer(r'\{', text):
            try:
                value, length = json.JSONDecoder().raw_decode(text[match.start():])
                raw = text[match.start():match.start() + length]
                if isinstance(value, dict) and keys.intersection(value):
                    candidates.append((len(raw), raw))
            except (ValueError, RecursionError):
                continue
    return max(candidates, key=lambda item: item[0])[1] if candidates else None


def empty_arguments(raw):
    try:
        return parse_json(raw) == {}
    except ValidationError:
        return True


def minimal_example(schema):
    kind = schema['type']
    if 'enum' in schema and schema['enum']:
        return schema['enum'][0]
    if kind == 'object':
        return {key: minimal_example(schema['properties'][key]) for key in schema.get('required', [])}
    if kind == 'array':
        count = schema.get('minItems', 0)
        if schema['items']['type'] == 'object':
            count = max(count, min(1, schema.get('maxItems', 1)))
        try:
            result = [minimal_example(schema['items']) for _ in range(count)]
            _validate(result, schema)
            return result
        except ValidationError:
            if schema.get('minItems', 0) == 0:
                return []
            raise
    if kind in ('number', 'integer'):
        return schema.get('minimum', 0)
    if kind == 'boolean':
        return False
    return 'valor'[:schema.get('maxLength', 5)]


def skeleton(schema, structural=False):
    if structural and 'ranking' in schema.get('properties', {}):
        entry = dict(service='<servicio distinto>', failure_type='<tipo permitido>',
                     evidence_ids=['<id observado>'], confidence='<confianza 0..1>')
        return json.dumps(dict(ranking=[{**entry, 'service': f'<servicio distinto {i}>'} for i in (1, 2, 3)],
                               missing_signals=['<señal faltante si procede>'], confidence='<confianza 0..1>'),
                          ensure_ascii=False, separators=(',', ':'))
    value = minimal_example(schema)
    if 'ranking' in schema.get('properties', {}):
        value['ranking'] = []
    _validate(value, schema)
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def validation_feedback(error, schema, raw, max_chars=900, local_validate=None, *, ignore_unknown_fields=False):
    suffix = '; ejemplo mínimo válido: ' + skeleton(schema)
    if len(suffix) + 32 > max_chars:
        raise ValueError('validation_error_max_chars insuficiente para el esqueleto del esquema')
    try:
        value = parse_json(raw)
    except ValidationError:
        value = None
    extras, missing = structure_issues(value, schema)
    normalized = normalize_fields(value, schema, ignore_unknown_fields)
    parts = []
    # La causa real debe preceder a las sugerencias sobre campos ya ignorados.
    if value is None:
        parts.append('argumentos vacíos o no decodificables')
    elif local_validate and not missing:
        try:
            local_validate(value)
        except ValidationError as local:
            parts.append('entrega inválida: ' + str(local))
    if extras:
        parts.append(('campos ignorados (no invalidan): ' if ignore_unknown_fields else
                      'campos desconocidos (invalid_fields): ') + ', '.join(extras))
    if missing:
        parts.append('faltan campos obligatorios: ' + ', '.join(missing))
    # Índice derivado del contrato; no contiene nombres especiales del diagnóstico.
    locations = {}
    def index(contract, path):
        if contract['type'] == 'object':
            for key, child in contract['properties'].items():
                locations.setdefault(key, []).append(path)
                index(child, path + '.' + key)
        elif contract['type'] == 'array':
            index(contract['items'], path + '[]')
    index(schema, 'parameters')
    for route in extras:
        parent, _, key = route.rpartition('.')
        contract_parent = re.sub(r'\[\d+\]', '[]', parent)
        targets = [p for p in locations.get(key, []) if p.startswith(contract_parent + '.')]
        if targets:
            parts.append(key + ' va DENTRO de ' + ' o '.join(targets) + ', no en ' + parent)
    if not parts:
        # Solo códigos del validador local; nunca incorporar el texto de error recibido.
        if value is None or value == {}:
            parts.append('argumentos vacíos o no decodificables')
        else:
            try:
                _validate(normalized, schema)
            except ValidationError as local:
                parts.append('estructura inválida: ' + str(local))
            else:
                # Los errores semánticos también se calculan sin texto externo.
                try:
                    if local_validate:
                        local_validate(value)
                except ValidationError as local:
                    parts.append('entrega inválida: ' + str(local))
                else:
                    parts.append('entrega inválida: comprueba citas observadas y candidatos únicos')
    if value == {}:
        parts.insert(0, 'argumentos vacíos o no decodificables')
    text = '; '.join(parts)
    room = max_chars - len(suffix)
    return (text if len(text) <= room else text[:room - 1] + '…') + suffix
