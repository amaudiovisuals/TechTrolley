"""Lossless, opt-in wire representation of the full inventory scan index."""

SCAN_INDEX_FORMAT = 'tt-scan-index-v1'


def pack_scan_index(records):
    """Share each ordered field-name shape, preserving absent keys and values."""
    shape_ids = {}
    shapes = []
    rows = []
    for record in records:
        keys = tuple(record)
        if keys not in shape_ids:
            shape_ids[keys] = len(shapes)
            shapes.append(list(keys))
        rows.append([shape_ids[keys], *record.values()])
    return {
        'format': SCAN_INDEX_FORMAT,
        'count': len(rows),
        'shapes': shapes,
        'rows': rows,
    }
