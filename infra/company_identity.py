"""Exact alias matching across canonical companies and legacy followed IDs."""
from infra import settings


def canonical_company_id(name, aliases=()):
    key = lambda value: ''.join(value.lower().split())
    names = {key(value) for value in [name, *aliases] if value}
    for cid, info in settings.aliases().get('companies', {}).items():
        if names & {key(value) for value in [info['name'], *info.get('aliases', [])]}:
            return cid
    return None
