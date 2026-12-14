"""Ejecuta un .dfw sobre DuckDB: origenes (CSV / BD), processors como SQL, destinos a disco o S3 (MinIO)."""
from __future__ import annotations

from .core import BS, q, lit, Unsupported, Ctx, _NUM_RE
from .sources import _qlik_symbols, _source, _per_col
from .expr import _FUNCS, _TEXT_FUNCS, _first_arg_end, _cast_text_args, qexpr, _cond
from .dates import _DATE_TOKENS, _jfmt, _TRUNC, _derived, _AUTO_DATES, _date
from .typed import _ROUND, _FMT, _format_number, _typed
from .graph import run_processor, run_graph, _qlik_text_format, _write, run

__all__ = ['BS', '_AUTO_DATES', '_DATE_TOKENS', '_FMT', '_FUNCS', '_NUM_RE', '_ROUND', '_TEXT_FUNCS', '_TRUNC', 'Ctx', 'Unsupported', '_cast_text_args', '_cond', '_date', '_derived', '_first_arg_end', '_format_number', '_jfmt', '_per_col', '_qlik_symbols', '_qlik_text_format', '_source', '_typed', '_write', 'lit', 'q', 'qexpr', 'run', 'run_graph', 'run_processor']
