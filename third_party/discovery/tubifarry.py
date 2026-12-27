"""Patterns extracted from TypNull/Tubifarry at 962a07d4.
Copyright (c) 2026 TypNull. See Tubifarry-LICENSE.txt.
"""
SOURCE = r"^([a-zA-Z0-9]+)((?:(?::?(?:!=|<=|>=|<|>|=)|:)\d+)*)$"
CONDITION = r"(:?(?:!=|<=|>=|<|>|=)|:)(\d+)"
TARGET = r"^([a-zA-Z0-9]+)(?::(\d+)k?)?(?::(\d+))?(?::(cbr))?$"
ARTIST_TAG = r"^([a-zA-Z]+)(?:-(\d+)k?)?$"
