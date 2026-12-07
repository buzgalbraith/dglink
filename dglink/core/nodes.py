import math
import os
import polars as pl

from .tsv import clean_tsv_text

def _is_empty(val) -> bool:
    # Standardize empty data representation (pandas fills missing cells with NaN)
    if val is None or (isinstance(val, float) and math.isnan(val)):
        return True
    return str(val).replace('"', "").replace("'", "").strip() in ("", "None")


def _records_to_dataframe(records, attributes: list, max_items: int | None = 20) -> pl.DataFrame:
    """Node or edge records as a DataFrame with one column per attribute.

    ``string[]`` attributes become list[str] columns (items cleaned as when
    written, empty items dropped, sorted, at most `max_items`; None keeps all),
    others String columns. Values are cleaned with ``clean_tsv_text``; a record
    missing an attribute gets "" (or an empty list).
    """
    columns = {}
    for col in attributes:
        if ":string[]" in col:
            vals = []
            for r in records:
                v = r.get(col, "")
                items = sorted({clean_tsv_text(x, array_item=True)
                                for x in (v if isinstance(v, (set, list, tuple)) else [v])} - {""})
                vals.append(items[:max_items] if max_items is not None else items)
            columns[col] = pl.Series(col, vals, dtype=pl.List(pl.String))
        else:
            vals = [clean_tsv_text(None if (v := r.get(col, "")) == "None" else v) for r in records]
            columns[col] = pl.Series(col, vals, dtype=pl.String)
    return pl.DataFrame(columns)


class Node:
    def __init__(self, attribute_names: list, attributes: dict = None):
        if attribute_names is not None:
            self.attribute_names = attribute_names
            self.attributes = {attribute: "" for attribute in self.attribute_names}
            if attributes is not None:
                for i, attribute in enumerate(self.attribute_names):
                    if type(attributes) == dict:
                        if attribute in attributes:
                            self.attributes[attribute] = attributes[attribute]
                        else:
                            self.attributes[attribute] = ""
                    else:
                        self.attributes[attribute] = attributes[i]
        elif attributes is not None:
            self.attributes = attributes
            self.attribute_names = [attribute for attribute in self.attributes]
        else:
            self.attribute_names = []
            self.attributes = {}

    def __getitem__(self, key: str):
        return self.attributes[key]

    def __setitem__(self, key, value):
        self.attributes[key] = value

    def __delitem__(self, key):
        del self.attributes[key]

    def __len__(self):
        return len(self.attribute_names)

    def __str__(self):
        return str(self.attributes)

    def get_attribute_names(self):
        print(", ".join(self.attribute_names))


class NodeSet:
    def __init__(
        self,
        attributes: list = [],
        node_set_name: str = "",
        node_type: str = "",
    ):
        self.node_set_name = node_set_name
        self.path = ""
        self.nodes = dict()
        self.node_type = node_type
        self.attributes = attributes
        self.set_attributes = [x for x in self.attributes if "string[]" in x]

    def __getitem__(self, key: str):
        return self.nodes.get(key, None)

    def __len__(self):
        return len(self.nodes)

    def __str__(self):
        rep = ""
        for node in self.nodes:
            rep += f"{node}:{str(self.nodes[node])}\n"
        return rep

    def update_nodes(self, new_node: dict, new_node_id=None, fill_empty: bool = False):
        """Add a node, or merge it into an existing one.

        string[] attributes are unioned. Other attributes keep their first
        value unless `fill_empty`, in which case an empty value is filled in
        (an existing value is never overwritten).
        """
        self.set_attributes = [x for x in self.attributes if "string[]" in x]
        new_node_id = new_node_id or new_node.get("curie:ID", "no_id")
        if new_node_id in self.nodes:
            for attribute in self.attributes:
                attr_val = new_node.get(attribute, "")
                if attribute in self.set_attributes:
                    attr_val = set([attr_val]) if type(attr_val) == str else attr_val
                    self.nodes[new_node_id][attribute] = self.nodes[new_node_id][
                        attribute
                    ].union(attr_val)
                elif (
                    fill_empty
                    and _is_empty(self.nodes[new_node_id][attribute])
                    and not _is_empty(attr_val)
                ):
                    self.nodes[new_node_id][attribute] = attr_val
        else:
            self.nodes[new_node_id] = dict()
            for attribute in self.attributes:
                attr_val = new_node.get(attribute, "")
                if attribute not in self.set_attributes:
                    self.nodes[new_node_id][attribute] = attr_val
                else:
                    if attr_val != "":
                        attr_val = (
                            set([attr_val]) if type(attr_val) == str else attr_val
                        )
                        self.nodes[new_node_id][attribute] = attr_val
                    else:
                        self.nodes[new_node_id][attribute] = set()

    def load_node_set(self, path):
        self.path = path
        if os.path.exists(self.path):
            df = pl.read_csv(self.path, separator="\t")
            df = df.fill_null("")

            if len(self.attributes) == 0:
                self.attributes = df.columns

            # Process rows efficiently with Polars
            for row in df.iter_rows(named=True):
                curie = row[self.attributes[0]]
                self.nodes[curie] = dict()

                for attribute in self.attributes:
                    val = row.get(attribute, "")

                    if ":string[]" in attribute:
                        val = set(str(val).replace('"', "").replace("'", "").split(";"))

                    self.nodes[curie][attribute] = val

    def write_node_set(self, path, pascalify: bool = False):
        if pascalify:
            self.pascalify_nodes()
        with open(path, "w") as f:
            f.write("\t".join(self.attributes) + "\n")
            for curie in self.nodes:
                write_str = ""
                for col in self.attributes:
                    val = self.nodes[curie][col]
                    if type(val) == set:
                        # Sort for deterministic output, then take max of 20. For
                        # file_id the true count is kept in n_files:int (see
                        # dglink.core.tabular_data.add_evidence_counts)
                        val = sorted(val, key=str)[:20]
                        items = (clean_tsv_text(v, array_item=True) for v in val)
                        joined = ";".join(
                            v for v in items if v
                        )  # Also skip empty strings within the set
                        val = f'"{joined}"' if joined else ""
                    elif val is None or val == "None":
                        val = ""
                    else:
                        val = clean_tsv_text(val)
                    write_str += f"{val}" + "\t"
                write_str = write_str.replace('""', "")
                f.write(write_str[:-1] + "\n")

    def to_dataframe(self, max_items: int | None = 20) -> pl.DataFrame:
        """Nodes as a DataFrame; ``string[]`` attributes become list[str] columns.

        `max_items` caps each list as ``write_node_set`` does (None keeps all).
        """
        return _records_to_dataframe(self.nodes.values(), self.attributes, max_items)

    def pascalify_nodes(self):
        # Prevent being called twice in case already done
        pascalify = lambda x: "".join(
            w.capitalize() for w in x.replace("biolink:", "").split("_")
        )
        nodes = {}
        for node_id, node_rep in self.nodes.items():
            node_rep = node_rep.copy()
            raw_label = node_rep[":LABEL"]
            node_rep[":LABEL"] = pascalify(raw_label)
            node_rep["raw_label"] = raw_label
            nodes[node_id] = node_rep
        self.nodes = nodes
