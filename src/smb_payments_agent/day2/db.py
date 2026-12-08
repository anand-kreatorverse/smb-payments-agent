"""Tiny database helper shared by Day 2+ code."""
import os

import psycopg
from dotenv import load_dotenv
from psycopg.rows import dict_row

load_dotenv()


def connect() -> psycopg.Connection:
    """Open a connection; rows come back as dicts. Use as `with connect() as conn:`."""
    return psycopg.connect(
        os.environ["DATABASE_URL"],
        row_factory=dict_row,
        prepare_threshold=None,  # safe with Supabase's connection pooler
        connect_timeout=15,
    )
