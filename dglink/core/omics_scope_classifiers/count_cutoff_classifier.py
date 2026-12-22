"""
Classify omics scope from the number of distinct genes alone.

Cheap and assay-agnostic, so it is the fallback when a portal gives no assay
metadata. Known failure modes: untargeted proteomes (~8k proteins) and
miRNA-seq (~2k miRNAs) fall under the genome-wide bound, and small targeted
panels (RPPA, ~150) fall under the reported bound.
"""
from .omics_scope_classifier import OmicsScopeClassifier
from .scope import Scope, ScopeContext, ScopeDecision


class CountCutoffClassifier(OmicsScopeClassifier):
    name = "count_cutoff"

    def __init__(self, reported_max: int = 250, genome_wide_min: int = 10_000,
                 prefer_unit: bool = True) -> None:
        """Initialize the count cutoff classifier.

        Parameters
        ----------
        reported_max :
            Columns with fewer genes than this are reported.
        genome_wide_min :
            Columns with at least this many genes are genome-wide; columns in
            between are targeted.
        prefer_unit :
            If True, size by ``ctx.unit_n_genes`` (the group x assay union)
            when it is known, instead of the column's own ``n_genes``.
        """
        if not 0 < reported_max <= genome_wide_min:
            raise ValueError("Need 0 < reported_max <= genome_wide_min")
        self.reported_max = reported_max
        self.genome_wide_min = genome_wide_min
        self.prefer_unit = prefer_unit

    def classify(self, ctx: ScopeContext) -> ScopeDecision:
        use_unit = self.prefer_unit and ctx.unit_n_genes is not None
        n = ctx.unit_n_genes if use_unit else ctx.n_genes
        if n < self.reported_max:
            scope = Scope.REPORTED
        elif n >= self.genome_wide_min:
            scope = Scope.GENOME_WIDE
        else:
            scope = Scope.TARGETED
        basis = "unit" if use_unit else "column"
        return ScopeDecision(
            scope=scope,
            method=self.name,
            reason=(f"{n} genes ({basis}); cutoffs "
                    f"[{self.reported_max}, {self.genome_wide_min})"),
        )
