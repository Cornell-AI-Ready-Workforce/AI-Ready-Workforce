"""Move a source unit's selections and scenario pins onto the registered new engine."""

import hashlib
import json
from importlib.resources import files

import yaml
from aiw_scoring.engine_api import ENGINE_RUBRICS, compile_unit, library_choice_for

PREFIX = 'src/aiw_research/'
DIMENSION_OF = {'des': 'description', 'del': 'delegation', 'dis': 'discernment', 'dil': 'diligence'}


SNAPSHOTS = ("s3", "s4")


def upgrade(raw, metadata, resolved, snapshot, *, omit_dil_4=False):
    package = files('aiw_scoring')
    engines = [json.loads(package.joinpath(path.removeprefix(PREFIX)).read_bytes())
               for path in ENGINE_RUBRICS]
    target = json.loads(package.joinpath(f'schemas/library/snapshots/{snapshot}.json').read_bytes())
    engine = engines[ENGINE_RUBRICS.index(target['engine_rubric']['file'])]
    source = metadata['rubric']
    if source in ENGINE_RUBRICS:
        # Package pins are immutable. Only the copy gets a scenario-local library choice.
        previous = engines[ENGINE_RUBRICS.index(source)]
        metadata['rubric'] = 'scenario/library-rubric.json'
        if metadata['rubric'] in raw:
            raise ValueError('library_rubric_path_exists')
    else:
        previous = json.loads(raw[source])
    registered = {row['id'] for rubric in engines for row in rubric['items']}
    engine['items'].extend(row for row in previous['items'] if row['id'] not in registered)
    for key in ('scenario_id', 'protected_match'):
        if key in previous:
            engine[key] = previous[key]
    if previous['revision'] not in {rubric['revision'] for rubric in engines}:
        engine['revision'] = previous['revision']
    engine['owner_locks'] = list(dict.fromkeys([*engine['owner_locks'], *(lock for lock in previous['owner_locks'] if lock != 'L630'), 'L672']))
    tiers = json.loads(package.joinpath(engine['tiers']['file'].removeprefix(PREFIX)).read_bytes())
    for item, tier in resolved.rubric.tiers.items():
        if item in tiers or item not in registered:
            tiers[item] = dict(tier)
    canonical_tiers = package.joinpath(engine['tiers']['file'].removeprefix(PREFIX)).read_bytes()
    if metadata.get('tiers') or tiers != json.loads(canonical_tiers):
        path = metadata.get('tiers') or 'scenario/library-tiers.json'
        text = (json.dumps(tiers, indent=2) + '\n').encode()
        raw[path] = text
        metadata['tiers'] = path
        engine['tiers'] = dict(file=path, block='document', sha256=hashlib.sha256(text).hexdigest())
    binding = json.loads(raw[metadata['binding']])
    binding['rubric_revision'] = binding['tier_source']['revision'] = engine['revision']
    if binding['scenario_id'] == 'study1':
        engine['scenario_id'] = binding['scenario_id'] = binding['tier_source']['scenario_id'] = 'recovery_day'
    for row in binding['facts']:
        previous_path = row['approved']['file']
        if previous_path.startswith('rating/'):
            new_path = 'scenario/' + previous_path.removeprefix('rating/')
            if new_path in raw:
                raise ValueError('library_facts_path_exists')
            raw[new_path] = raw.pop(previous_path)
            row['approved']['file'] = new_path
    binding['tier_source']['sha256'] = engine['tiers']['sha256']
    raw[metadata['binding']] = (json.dumps(binding, ensure_ascii=False, indent=2) + '\n').encode()
    # Compile without a library first so the generation pin selects the matching snapshot.
    chosen = set(library_choice_for(resolved)['items'])
    raw[metadata['rubric']] = (json.dumps(engine, ensure_ascii=False, indent=2) + '\n').encode()
    plain = compile_unit({path: data.decode() for path, data in raw.items()
                          if path not in ('unit.yaml', metadata.get('wording'))},
                         metadata['rubric'], metadata['binding'])
    choice = library_choice_for(plain)
    choice['items'] = {key: value for key, value in choice['items'].items()
                       if key.startswith('dis_') or key in chosen}
    if snapshot == 's4':
        # An s3 source without dil_4 also lacks the two gates. Restore them before
        # restricting the selection to declared dimensions.
        for gate in ('dil_5', 'dil_10'):
            choice['items'][gate] = target['items'][gate]
        if omit_dil_4:
            choice['items'].pop('dil_4', None)
    # L760: a unit that declares a subset carries only the items and gates of those dimensions.
    if metadata.get('dimensions') is not None:
        choice['items'] = {key: value for key, value in choice['items'].items()
                           if DIMENSION_OF[key[:3]] in metadata['dimensions']}
    engine.pop('exclude_items', None)
    engine['library'] = choice
    raw[metadata['rubric']] = (json.dumps(engine, ensure_ascii=False, indent=2) + '\n').encode()


def scalar_edit(text, node, value):
    start, end = node.start_mark.index, node.end_mark.index
    if node.style == "'":
        value = "'" + value.replace("'", "''") + "'"
    elif node.style:
        value = json.dumps(value)
    # A block scalar's span includes the line break before the next key.
    if node.style in ('|', '>'):
        end = len(text[:end].rstrip('\r\n'))
    return start, end, value


def repin_manifest(raw, resolved):
    """Change only the binding reference scalars, leaving every other manifest byte intact."""
    text = raw.decode('utf-8')
    tree = yaml.compose(text)

    def field(node, name):
        return next(value for key, value in node.value if key.value == name)

    reference = field(field(tree, 'flow_config'), 'scoring_binding')
    updates = []
    for key, value in (('id', resolved.binding_id), ('binding_sha256', resolved.binding_sha256),
                       ('facts_sha256', resolved.facts_sha256)):
        node = field(reference, key)
        if not isinstance(node, yaml.ScalarNode):
            raise ValueError('scoring_binding_scalar_required')
        if node.value == value:
            continue
        updates.append(scalar_edit(text, node, value))
    for start, end, value in sorted(updates, reverse=True):
        text = text[:start] + value + text[end:]
    yaml.safe_load(text)
    return text.encode('utf-8')
