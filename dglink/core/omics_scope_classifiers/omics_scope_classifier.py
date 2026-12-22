"""
Define the base omics scope classifier and build column contexts.

Omics scope classification runs after column selection: the selector decides
which columns hold entities, and an omics scope classifier decides what a kept
gene column's membership means (reported / targeted / genome-wide). Classifiers do
not drop anything; they label, so the decision stays reversible and the
column-selection benchmarks are unaffected.
"""
from abc import ABC, abstractmethod
from collections.abc import Mapping
import logging
from pathlib import Path

from ..tabular_dataset import TabularDataset
from .scope import GENE_ENTITY_TYPES, ScopeContext, ScopeDecision

logger = logging.getLogger(__name__)


class OmicsScopeClassifier(ABC):
    name: str = NotImplemented

    @abstractmethod
    def classify(self, ctx: ScopeContext) -> ScopeDecision:
        """Return the scope of one gene column."""

    def contexts(self, table: TabularDataset,
                 file_id: str) -> dict[str, ScopeContext]:
        """Build contexts for the gene columns of one file's table.

        Without portal knowledge, only the local file name is known; portal
        classifiers (``AssayMetadataClassifier`` subclasses) add the portal
        and the file's assay metadata.

        Parameters
        ----------
        table :
            The grounded table, after column selection.
        file_id :
            The file's id, as yielded by the portal's tabular iterator.

        Returns
        -------
        :
            Column -> ScopeContext, for the gene columns only.
        """
        return build_contexts(table, file_name=Path(table.dataset_path).name)

    def execute(self, table: TabularDataset,
                contexts: Mapping[str, ScopeContext],
                verbose: bool = False) -> dict[str, ScopeDecision]:
        """Classify the given columns of `table`, mutating it in place.

        Sets ``table.entity_omics_scope`` to ``{column: Scope}`` for the
        classified columns. Columns without a context (e.g. non-gene columns)
        are left unscoped.

        Parameters
        ----------
        table :
            The table to label.
        contexts :
            Column -> ScopeContext for the columns to classify.
        verbose :
            If True, log each decision.

        Returns
        -------
        :
            Column -> ScopeDecision, with the method and reason.
        """
        decisions = {col: self.classify(ctx) for col, ctx in contexts.items()}
        table.entity_omics_scope = {col: d.scope
                                    for col, d in decisions.items()}
        if verbose:
            for col, d in decisions.items():
                logger.info(f"{col}: {d.scope.value} ({d.method}, "
                            f"{d.confidence:.2f}) {d.reason}")
        return decisions


def build_contexts(table: TabularDataset, file_name: str | None = None,
                   portal: str | None = None,
                   assay: Mapping[str, str] | None = None,
                   unit_n_genes: int | None = None, n_samples: int = 10,
                   max_headers: int = 40) -> dict[str, ScopeContext]:
    """Build a ScopeContext for each gene column of a grounded table.

    Only columns in ``table.entity_columns`` whose grounded entities include
    at least one gene or gene product are returned.

    Parameters
    ----------
    table :
        The grounded table, after column selection.
    file_name :
        The name of the file the table came from.
    portal :
        The portal key the assay rules match on (e.g. ``"pdc"``).
    assay :
        The file's assay metadata from the portal manifest.
    unit_n_genes :
        The number of distinct genes across the group's files of the same
        assay, if known.
    n_samples :
        The number of raw gene values to sample per column.
    max_headers :
        The maximum number of table headers to keep.

    Returns
    -------
    :
        Column -> ScopeContext.
    """
    headers = tuple(str(c)
                    for c in list(table.original_columns)[:max_headers])
    out = {}
    for col in table.entity_columns:
        ent, typ, raw = (table.table[f"{col}_{s}"]
                         for s in ("entity", "type", "raw_text"))
        is_gene = typ.isin(GENE_ENTITY_TYPES) & ent.notna()
        n_genes = int(ent[is_gene].nunique())
        if n_genes == 0:
            continue
        samples = raw[is_gene].dropna().astype(str).drop_duplicates()
        samples = samples.sample(min(n_samples, len(samples)),
                                 random_state=table.seed)
        out[col] = ScopeContext(
            column=str(col),
            n_genes=n_genes,
            file_name=file_name,
            portal=portal,
            assay=dict(assay) if assay else None,
            unit_n_genes=unit_n_genes,
            headers=headers,
            sample_values=tuple(samples.tolist()),
        )
    return out
