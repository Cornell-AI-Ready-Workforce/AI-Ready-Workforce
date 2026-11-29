"""Hook detection in the objective metrics keeps each hook's controlling sources."""

HOOKS = [{'id': 'rooms', 'title': 'the room capacity', 'level': 'missed', 'check_index': 1,
          'dimensions': ['discernment', 'diligence'], 'controlling_sources': ['sources/rooms.xlsx']}]


def test_hook_detection_keeps_controlling_sources():
    from app.services.observable_evidence import hook_detection
    hook = {**HOOKS[0], 'detection_terms': ['capacity'], 'resolution_terms': ['24 seats']}
    assert hook_detection([], {'materials': [{'metadata': {'candidate_visible': False, 'hooks': [hook]}}]}, '')[0]['controlling_sources'] == hook['controlling_sources']
