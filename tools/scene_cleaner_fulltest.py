"""Full-only real-byte consumer checks for replay_match_segment.clean_scene_fixups.

Install under tools/ and run `python tools/scene_cleaner_fulltest.py`.
"""

import struct
import unittest

import replay_match_segment as replay

BLOCKS = [
    ("RID_RESOURCES", 16, "resources"),
    ("RID_UNIT", 16, "Unit"),
    ("RID_BUILDING", 16, "Building"),
    ("RID_WINDOWWIDTH", 16, "holder"),
    ("RID_WINDOWHEIGHT", 16, "pointee"),
]
IDS = replay._scene_region_ids()
MODULES = (
    b"mh.dll\0".ljust(28, b"\0")
    + struct.pack("<III", 0x12345678, 0x10000, 1)
    + b"ddraw.dll\0".ljust(28, b"\0")
    + struct.pack("<III", 1, 0x10000, 0)
)
ENTRIES = [
    (0, 1, 0, 0, IDS["RID_WINDOWHEIGHT"], 4),
    (0, 2, 0, 4, 0x1234, 0),
    (0, 3, 0, 8, 0, 0),
    (1, 2, 0, 0, 0x1234, 0),
    (2, 2, 0, 0, 0x1234, 0),
    (3, 1, 0, 0, IDS["RID_WINDOWHEIGHT"], 4),
    (3, 2, 0, 4, 0x1234, 0),
    (3, 2, 1, 8, 0x4321, 0),
    (3, 3, 0, 12, 0, 0),
]


def fnv(data):
    h = 2166136261
    for value in data:
        h = ((h ^ value) * 16777619) & 0xFFFFFFFF
    return h


def trailer(entries):
    encoded = b"".join(struct.pack("<HBBIII", *entry) for entry in entries)
    return (
        struct.pack(
            "<IHHIIIIII", 0x5846484D, 1, 2, len(entries), fnv(MODULES + encoded), 7, 8, 9, 10
        )
        + MODULES
        + encoded
    )


def scene(entries=ENTRIES, with_trailer=True, blocks=BLOCKS, extra_payloads=()):
    # Two resource uint16 values form 0x72123456, an address-shaped dword.
    payloads = [struct.pack("<8H", 0x3456, 0x7212, 7, 8, 9, 10, 11, 12)]
    payloads += [bytes([i]) * 16 for i in range(1, len(BLOCKS))]
    payloads += list(extra_payloads)
    body = b"".join(
        struct.pack("<II", IDS[rid], len(data)) + data
        for (rid, _, _), data in zip(blocks, payloads)
    )
    nav = b"nav payload must remain identical"
    fix = trailer(entries) if with_trailer else b""
    header = bytearray(96)
    header[:8] = b"MHWRLD\x00\x01"
    struct.pack_into(
        "<IIII", header, 8, 2, replay._scene_schema(blocks, IDS), len(blocks), len(body)
    )
    struct.pack_into("<III", header, 84, 96 + len(body), len(nav), len(fix))
    return bytes(header) + body + nav + fix + b"MHOV\x01\x02immutable-tail"


def fix_span(blob):
    nav, length, fix = struct.unpack_from("<III", blob, 84)
    return nav + length, fix


class SceneCleanerConsumer(unittest.TestCase):
    def clean(self, blob):
        return replay.clean_scene_fixups(blob, blocks=BLOCKS)

    def test_scalar_entries_removed_pointer_entries_retained(self):
        original = scene()
        result, dropped, kept = self.clean(original)
        self.assertEqual((dropped, kept), (5, 4))
        old_start, old_len = fix_span(original)
        new_start, new_len = fix_span(result)
        self.assertEqual(original[:92], result[:92])
        self.assertEqual(original[96:old_start], result[96:new_start])
        self.assertEqual(original[old_start + old_len :], result[new_start + new_len :])
        self.assertEqual(
            original[old_start + 32 : old_start + 112], result[new_start + 32 : new_start + 112]
        )
        fixed = result[new_start : new_start + new_len]
        self.assertEqual(struct.unpack_from("<I", fixed, 8)[0], 4)
        self.assertEqual(struct.unpack_from("<I", fixed, 12)[0], fnv(fixed[32:]))
        self.assertEqual(fixed[112:], b"".join(struct.pack("<HBBIII", *e) for e in ENTRIES[5:]))
        self.assertEqual(self.clean(result), (result, 0, 4))

    def test_unhashed_lookup_and_cfg_preserves_cannot_replace_recorded_scalars(self):
        names = (
            "RID_PROGRESS_00E162E4",
            "RID_PROGRESS_00E5C0D8",
            "RID_BUILDING_00E5C9E4",
            "RID_UNIT_00E5F638",
            "RID_SPRITE_META",
            "RID_SPRITE_PIX_OFFSETS",
            "RID_STRAT_AI_TILE_SPIRAL_OFFSETS",
            "RID_STRAT_MOVE_MICROSTEPS",
            "RID_PATH",
            "RID_MAP_BFS_QUEUE_REGIONSPLIT",
            "RID_STRAT_BLDG_CELL_GRID",
            "RID_STRAT_GROUP_ROUTE_STEPS",
            "RID_STRAT_MOVE_DIR_TABLE",
            "RID_STRAT_FACING_TRIG_TABLE",
            "RID_STRAT_PATHTRACE_DIR_SPLIT_TABLE",
            "RID_MAP_DIR_STEP_DELTAS",
            "RID_STRAT_AI_EXPAND_SITE_X",
            "RID_STRAT_AI_EXPAND_SITE_Y",
            "RID_STRAT_AI_SPREAD_TILES",
            "RID_STRAT_PATHTRACE_DIRS",
            "RID_STRAT_PATHTRACE_DIR_MERGE_LUT",
            "RID_STRAT_GROUP_MEMBERS",
            "RID_STRAT_GROUP_MEMBER_TILE",
            "RID_STRAT_PATHTRACE_POS",
            "RID_SIGHT_AREA_7",
            "RID_SIGHT_AREA_8",
            "RID_SIGHT_AREA_9",
            "RID_SIGHT_AREA_10",
            "RID_TACT_FOV_DELTA_TABLE_72",
            "RID_TACT_FOV_DELTA_TABLE_120",
            "RID_TACT_FOV_DELTA_TABLE_360",
            "RID_STRAT_MOVE_PATH_HEADING_SCALE_MID",
            "RID_STRAT_ADVISOR_STAFF_THRESHOLD",
            "RID_STRAT_AI_PATROL_WANDER_BOUNCES",
        )
        blocks = BLOCKS + [(name, 16, name) for name in names]
        entries = ENTRIES + [(len(BLOCKS) + i, 3, 0, 0, 0, 0) for i in range(len(names))]
        payloads = [struct.pack("<4I", 0x79001234, 0x00390100, 0x00020200, 0x00190032)] * len(names)
        original = scene(entries, blocks=blocks, extra_payloads=payloads)
        cleaned, dropped, kept = replay.clean_scene_fixups(original, blocks=blocks)
        self.assertEqual((dropped, kept), (5 + len(names), 4))
        old_start, old_length = fix_span(original)
        new_start, new_length = fix_span(cleaned)
        self.assertEqual(original[96:old_start], cleaned[96:new_start])
        self.assertEqual(original[old_start + old_length :], cleaned[new_start + new_length :])
        self.assertEqual(
            cleaned[new_start + 112 : new_start + new_length],
            b"".join(struct.pack("<HBBIII", *entry) for entry in ENTRIES[5:]),
        )

    def test_old_no_trailer(self):
        old = scene(with_trailer=False)
        self.assertEqual(self.clean(old), (old, 0, 0))

    def test_recognized_no_trailer_still_validates_world(self):
        for offset in (12, 96):
            bad = bytearray(scene(with_trailer=False))
            bad[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(replay.Refusal):
                self.clean(bytes(bad))

    def test_recognized_truncated_header_refused(self):
        with self.assertRaises(replay.Refusal):
            self.clean(scene()[:50])

    def test_checksum_damage_refused_without_repair(self):
        bad = bytearray(scene())
        start, _ = fix_span(bad)
        bad[start + 12] ^= 1
        with self.assertRaises(replay.Refusal):
            self.clean(bytes(bad))

    def test_bad_framing_and_version_refused(self):
        for offset, value in ((0, 0), (4, 2)):
            bad = bytearray(scene())
            start, _ = fix_span(bad)
            if offset == 0:
                struct.pack_into("<I", bad, start, value)
            else:
                struct.pack_into("<H", bad, start + offset, value)
            with self.subTest(offset=offset), self.assertRaises(replay.Refusal):
                self.clean(bytes(bad))
        bad = bytearray(scene())
        start, length = fix_span(bad)
        struct.pack_into("<I", bad, 92, length + 1)
        with self.assertRaises(replay.Refusal):
            self.clean(bytes(bad))

    def test_semantic_invalid_entries_refused_even_with_valid_checksum(self):
        bads = [
            (99, 3, 0, 0, 0, 0),  # unknown holder
            (3, 2, 2, 0, 0, 0),  # nonexistent module
            (3, 2, 0, 0, 0x10000, 0),  # RVA beyond image
            (3, 3, 0, 13, 0, 0),  # dword crosses block
            (3, 4, 0, 0, 0, 0),  # unknown kind
            (3, 1, 0, 0, 0xFFFFFFFF, 0),  # unknown pointee
            (3, 1, 0, 0, IDS["RID_WINDOWHEIGHT"], 13),
        ]
        for bad in bads:
            with self.subTest(entry=bad), self.assertRaises(replay.Refusal):
                self.clean(scene([bad]))

    def test_block_identity_and_schema_refused(self):
        bad = bytearray(scene())
        struct.pack_into("<I", bad, 96, IDS["RID_WINDOWWIDTH"])
        with self.assertRaises(replay.Refusal):
            self.clean(bytes(bad))
        bad = bytearray(scene())
        bad[12] ^= 1
        with self.assertRaises(replay.Refusal):
            self.clean(bytes(bad))

    def test_current_and_legacy_task_schema(self):
        for version, header, row in ((1, 96, 1728), (2, 128, 1776)):
            tasks = bytearray(header + 10 * row)
            struct.pack_into("<10I", tasks, 0, 0x31524F51, version, 2, 5, 8, 8, 9, 4, 7, len(tasks))
            struct.pack_into("<2I", tasks, 40, 9, 3)
            struct.pack_into("<I", tasks, 72, 3)
            if version == 2:
                struct.pack_into("<2I", tasks, 76, 9, 1)
            recorded = BLOCKS + [("RID_ORDER_TASKS", header, "order_tasks")]
            current = BLOCKS + [("RID_ORDER_TASKS", 128, "order_tasks")]
            original = scene(blocks=recorded, extra_payloads=[tasks])
            cleaned, dropped, kept = replay.clean_scene_fixups(original, blocks=current)
            self.assertEqual((dropped, kept), (5, 4))
            old_start, old_len = fix_span(original)
            new_start, new_len = fix_span(cleaned)
            self.assertEqual(original[96:old_start], cleaned[96:new_start])
            self.assertEqual(original[old_start + old_len :], cleaned[new_start + new_len :])


if __name__ == "__main__":
    unittest.main()
