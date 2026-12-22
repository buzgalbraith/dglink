"""
Classify omics scope from portal assay metadata.

The rules encode experiment design (is the assay untargeted, a curated panel,
or a list of calls?), which counts cannot see. Rules are matched in order,
case-insensitively; the first match wins. Columns whose assay matches no rule
(or that have no assay metadata, e.g. NCI General Commons files) go to the
fallback classifier, chosen at run time (count cutoff, LLM, ...).

A portal subclasses ``AssayMetadataClassifier`` with configuration only:
``portal``, ``assay_scope_rules``, ``default_manifest`` and the
``manifest_*`` columns of its cached TSV manifest (see
``NciProteomicCommonsOmicsScopeClassifier``). A portal whose metadata comes
from elsewhere overrides ``load_file_assays``. The subclass is then all an
assemble script passes to ``get_tabular_data``. For a merged graph, one plain
instance with every portal's rules and merged ``file_assays`` does the same,
since each rule only fires for its own portal.
"""
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import logging
from pathlib import Path
from typing import NamedTuple

import polars as pl

from ..tabular_dataset import TabularDataset
from .count_cutoff_classifier import CountCutoffClassifier
from .llm_scope_classifier import LLMScopeClassifier
from .omics_scope_classifier import OmicsScopeClassifier, build_contexts
from .scope import Scope, ScopeContext, ScopeDecision

logger = logging.getLogger(__name__)

# Fallback name -> classifier class, built with its defaults when a portal
# classifier is given the name. ``llm`` defers to a count cutoff itself when
# it fails or is unsure. For other settings, pass a classifier instance.
FALLBACKS: dict[str, type[OmicsScopeClassifier]] = {
    "count": CountCutoffClassifier,
    "llm": LLMScopeClassifier,
}
FALLBACK_KINDS = tuple(FALLBACKS)
DEFAULT_FALLBACK_KIND = "count"


def _resolve_fallback(
        fallback: OmicsScopeClassifier | str | None) -> OmicsScopeClassifier:
    """Return `fallback` as a classifier, building a named one with its defaults.

    Parameters
    ----------
    fallback :
        A classifier (returned as is), one of ``FALLBACK_KINDS``, or None
        for ``DEFAULT_FALLBACK_KIND``.

    Returns
    -------
    :
        The fallback classifier.
    """
    if fallback is None:
        fallback = DEFAULT_FALLBACK_KIND
    if isinstance(fallback, str):
        if fallback not in FALLBACKS:
            raise ValueError(f"Unknown omics scope fallback {fallback!r}; "
                             f"expected one of {FALLBACK_KINDS}")
        return FALLBACKS[fallback]()
    return fallback

class FileAssay(NamedTuple):
    """Store what a portal manifest says about one file."""

    file_name: str | None
    assay: Mapping[str, str] | None


@dataclass(frozen=True)
class AssayRule:
    """Assign a scope to the files of one portal whose assay matches.

    A ``match`` value may be a string or a tuple of acceptable strings.
    """

    portal: str
    match: Mapping[str, str | tuple[str, ...]]
    scope: Scope
    note: str = ""

    def matches(self, ctx: ScopeContext) -> bool:
        """Check if `ctx` is from this rule's portal and has every field."""
        if (ctx.portal or "").lower() != self.portal.lower() or not ctx.assay:
            return False
        assay = {k.lower(): str(v).lower() for k, v in ctx.assay.items()
                 if v is not None}
        for key, want in self.match.items():
            wants = (want,) if isinstance(want, str) else want
            if assay.get(key.lower()) not in {w.lower() for w in wants}:
                return False
        return True


def read_manifest(manifest_path: Path | str, columns: Sequence[str],
                  id_column: str = "file_id") -> pl.DataFrame:
    """Read columns of a TSV manifest as strings, one row per file id.

    Parameters
    ----------
    manifest_path :
        The TSV manifest, one row per (group, file).
    columns :
        The columns to read besides `id_column`.
    id_column :
        The file id column. When a file appears in several rows (e.g. once
        per case), the first row is kept.

    Returns
    -------
    :
        The manifest's `id_column` and `columns`, one row per file id.
    """
    columns = list(dict.fromkeys([id_column, *columns]))
    df = pl.read_csv(manifest_path, separator="\t", columns=columns,
                     infer_schema_length=0)
    return df.unique(subset=id_column, keep="first", maintain_order=True)


def lookup_file_assay(file_assays: Mapping[str, FileAssay] | None,
                      file_id: str) -> FileAssay | None:
    """Look up a file by id, then by id without its CURIE prefix.

    Manifests use bare file ids (``<uuid>``) while the pipeline yields
    prefixed ones (``ncipdc:<uuid>``).
    """
    if not file_assays:
        return None
    hit = file_assays.get(file_id)
    if hit is None and ":" in str(file_id):
        hit = file_assays.get(str(file_id).split(":", 1)[1])
    return hit


class AssayMetadataClassifier(OmicsScopeClassifier):
    name = "assay_metadata"
    # Set by portal subclasses
    portal: str | None = None
    assay_scope_rules: tuple[AssayRule, ...] = ()
    default_manifest: Path | str | None = None
    # TSV manifest layout, read by the default load_file_assays: one row per
    # (group, file); assay key -> column; values that mean "absent"
    manifest_id_column: str = "file_id"
    manifest_name_column: str = "file_name"
    manifest_assay_columns: Mapping[str, str] = {}
    manifest_extra_columns: tuple[str, ...] = ()
    manifest_missing_values: frozenset[str] = frozenset()

    def __init__(self, rules: Sequence[AssayRule] | None = None,
                 fallback: OmicsScopeClassifier | str | None = DEFAULT_FALLBACK_KIND,
                 manifest_path: Path | str | None = None,
                 file_assays: Mapping[str, FileAssay] | None = None) -> None:
        """Initialize the assay metadata classifier.

        Parameters
        ----------
        rules :
            The assay rules. If not given, the class's ``assay_scope_rules``
            are used; ``()`` sends every file to the fallback. Each rule only
            fires for its own portal, so the rules of several portals can be
            concatenated.
        fallback :
            The classifier for files that no rule matches: a classifier, or
            one of ``FALLBACK_KINDS`` (``"count"``: count cutoff; ``"llm"``:
            LLM, then count cutoff; makes API calls), built with its
            defaults. None means ``"count"``. Pass an instance for other
            settings, or to share one LLM budget and cache across portals.
        manifest_path :
            The manifest to read instead of ``default_manifest``. It is read
            on first use, by ``load_file_assays``.
        file_assays :
            File id -> FileAssay to use instead of reading a manifest (e.g.
            the merged tables of several portals).
        """
        self.rules = tuple(self.assay_scope_rules if rules is None else rules)
        self.manifest_path = (manifest_path if manifest_path is not None
                              else self.default_manifest)
        self._file_assays = (dict(file_assays) if file_assays is not None
                             else None)
        self.fallback = _resolve_fallback(fallback)

    def file_name(self, row: Mapping[str, str | None]) -> str | None:
        """Return a file's name from its manifest row.

        Override to name files differently (e.g. by their local path).
        """
        return row[self.manifest_name_column]

    def load_file_assays(
            self, manifest_path: Path | str | None) -> dict[str, FileAssay]:
        """Read file id -> FileAssay from the portal's TSV manifest.

        The manifest's layout is given by the ``manifest_*`` attributes.
        Override for portals whose metadata is not a TSV of this shape.

        Parameters
        ----------
        manifest_path :
            The manifest. If None, there is no metadata and ``{}`` is
            returned.
        """
        if manifest_path is None:
            return {}
        df = read_manifest(
            manifest_path,
            columns=[self.manifest_name_column,
                     *self.manifest_assay_columns.values(),
                     *self.manifest_extra_columns],
            id_column=self.manifest_id_column,
        )
        out = {}
        for r in df.iter_rows(named=True):
            assay = {
                key: r[col] for key, col in self.manifest_assay_columns.items()
                if r[col] and r[col] not in self.manifest_missing_values
            }
            out[r[self.manifest_id_column]] = FileAssay(self.file_name(r),
                                                        assay or None)
        return out

    @property
    def file_assays(self) -> dict[str, FileAssay]:
        """Return the file metadata, reading the manifest on first use.

        A missing manifest gives ``{}`` with a warning.
        """
        if self._file_assays is None:
            try:
                self._file_assays = self.load_file_assays(self.manifest_path)
            except FileNotFoundError:
                logger.warning(f"No {self.portal} manifest at "
                               f"{self.manifest_path}; its files get no name "
                               f"or assay metadata")
                self._file_assays = {}
        return self._file_assays

    def contexts(self, table: TabularDataset,
                 file_id: str) -> dict[str, ScopeContext]:
        """Build contexts for a file's gene columns with its portal metadata.

        Adds this portal and the file's manifest name and assay to each
        context.
        """
        fa = lookup_file_assay(self.file_assays, file_id)
        return build_contexts(
            table,
            file_name=(fa.file_name if fa and fa.file_name
                       else Path(table.dataset_path).name),
            portal=self.portal,
            assay=fa.assay if fa else None,
        )

    def classify(self, ctx: ScopeContext) -> ScopeDecision:
        for rule in self.rules:
            if rule.matches(ctx):
                return ScopeDecision(scope=rule.scope, method=self.name,
                                     reason=rule.note)
        d = self.fallback.classify(ctx)
        why = ("no assay metadata" if not ctx.assay
               else f"no rule for {ctx.assay_json()}")
        return ScopeDecision(
            scope=d.scope,
            method=f"{self.name}>{d.method}",
            confidence=d.confidence,
            reason=f"{why}; {d.reason}",
            extra=d.extra,
        )
