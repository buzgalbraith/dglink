"""
Biolink conformance of the NF Data Portal label / predicate mappings.

NF_KG_SCHEMA maps (subject, object) -> predicate. Subjects / objects are NF raw labels,
metadata field names (grounded fields can take any category in their allow-list) or the
few special object names in SPECIAL_OBJECTS. Each predicate is checked against the
Biolink domain / range for every category its subject and object can have.
"""

from functools import lru_cache

import pytest

from dglink.core.validate_biolink import (
    BIOLINK_MODEL_VERSION,
    _toolkit,
    is_valid_category,
    is_valid_predicate,
)
from dglink.portals.nf_data_portal.constants import (
    NF_DEFAULT_BIOLINK_CATEGORY,
    NF_GENE_CATEGORIES,
    NF_GROUND_FIELD_CATEGORIES,
    NF_KG_SCHEMA,
    NF_LABEL_TO_BIOLINK,
    NF_TOOL_GENE_FIELDS,
    NF_TOOL_SPECIES_HEAD,
    NF_TOOL_TYPE_TO_BIOLINK,
    NF_UNGROUNDED_CATEGORY,
    NF_UNGROUNDED_GENE_CATEGORY,
)

## schema names that are neither raw labels nor grounded fields
SPECIAL_OBJECTS = {
    "wiki_mention": {"biolink:NamedThing"},  ## any grounded entity
    "organism": {"biolink:OrganismTaxon"},
    "predicted_relatedStudies_GL": {"biolink:Study"},
    "species": {"biolink:OrganismTaxon"},  ## tools view species, via NF_SPECIES_TO_TAXON
    **{field: NF_GENE_CATEGORIES | {NF_UNGROUNDED_GENE_CATEGORY} for field in NF_TOOL_GENE_FIELDS},
    ## a tool's species-edge subject, by its category
    **{head: {category} for category, head in NF_TOOL_SPECIES_HEAD.items()},
}

## schema pairs whose ends are treated as Biolink "ontology class" (a mixin no concrete
## category can carry). Biolink's ontology class description: "nodes in a biolink compatible
## KG can be considered both instances of biolink classes, and OWL classes in their own right",
## so a strain taxon can be subclass_of its species taxon.
ONTOLOGY_CLASS_PAIRS = {("tool_strain", "species")}


def test_biolink_model_version():
    assert _toolkit().get_model_version() == BIOLINK_MODEL_VERSION == "4.4.3"


def _categories(name):
    if name in NF_GROUND_FIELD_CATEGORIES:
        return NF_GROUND_FIELD_CATEGORIES[name] | {NF_UNGROUNDED_CATEGORY[name]}
    if name in SPECIAL_OBJECTS:
        return SPECIAL_OBJECTS[name]
    if name in ("tool", "tool_model"):
        ## refined per row by the tool's resourceType
        return {NF_LABEL_TO_BIOLINK["tool"]} | set(NF_TOOL_TYPE_TO_BIOLINK.values())
    return {NF_LABEL_TO_BIOLINK[name]}


@lru_cache(maxsize=None)
def _ancestors(category):
    ## includes mixins (e.g. "thing with taxon") and the category itself
    return set(_toolkit().get_ancestors(category, mixin=True, reflexive=True))


@pytest.mark.parametrize(
    "label, category",
    sorted(NF_LABEL_TO_BIOLINK.items())
    + sorted(NF_TOOL_TYPE_TO_BIOLINK.items())
    + sorted(NF_UNGROUNDED_CATEGORY.items())
    + sorted((f, c) for f, cats in NF_GROUND_FIELD_CATEGORIES.items() for c in cats)
    + [("gene", c) for c in sorted(NF_GENE_CATEGORIES | {NF_UNGROUNDED_GENE_CATEGORY})]
    + [("default", NF_DEFAULT_BIOLINK_CATEGORY)],
)
def test_category_is_concrete(label, category):
    assert category.startswith("biolink:")
    assert is_valid_category(category), f"{label} -> {category}"


@pytest.mark.parametrize("edge, predicate", sorted(NF_KG_SCHEMA.items()))
def test_predicate_is_valid(edge, predicate):
    assert predicate.startswith("biolink:")
    assert is_valid_predicate(predicate), f"{edge} -> {predicate}"


@pytest.mark.parametrize("edge", sorted(NF_KG_SCHEMA))
def test_schema_names_resolve(edge):
    for name in edge:
        assert _categories(name), f"{name} in {edge} has no category"


@pytest.mark.parametrize(
    "subject, object_, subject_cat, object_cat",
    [
        (s, o, sc, oc)
        for (s, o) in sorted(NF_KG_SCHEMA)
        for sc in sorted(_categories(s))
        for oc in sorted(_categories(o))
    ],
)
def test_domain_and_range(subject, object_, subject_cat, object_cat):
    predicate = _toolkit().get_element(NF_KG_SCHEMA[(subject, object_)])
    if (subject, object_) in ONTOLOGY_CLASS_PAIRS:
        assert predicate.domain == predicate.range == "ontology class"
        assert subject_cat == object_cat == "biolink:OrganismTaxon"
        return
    if predicate.domain:
        assert predicate.domain in _ancestors(subject_cat), (
            f"{predicate.name} ({subject} -> {object_}): subject {subject_cat} is not a {predicate.domain}"
        )
    if predicate.range:
        assert predicate.range in _ancestors(object_cat), (
            f"{predicate.name} ({subject} -> {object_}): object {object_cat} is not a {predicate.range}"
        )
