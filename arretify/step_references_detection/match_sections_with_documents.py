#
# Copyright (c) 2025 Direction générale de la prévention des risques (DGPR).
#
# This file is part of Arrêtify.
# See https://github.com/mte-dgpr/arretify for further info.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
from typing import Sequence

from arretify.regex_utils import regex_tree
from arretify.semantic_tag_specs import DocumentReferenceSpec, SectionReferenceSpec
from arretify.types import DocumentContext, ProtectedTag, ProtectedTagOrStr
from arretify.utils.html import INLINE_TAG_TYPES, ensure_tag_id, get_group_id, is_tag
from arretify.utils.html_semantic import is_semantic_tag, update_semantic_tag_data

CONNECTOR_SECTION_TO_PARENT_NODE = regex_tree.Group(
    regex_tree.Sequence(
        [
            # Allows a maximum of 3 random words before the connector
            r"^(\s*[^.,;\s]+){0,3}\s*",
            regex_tree.Branching(
                [
                    r"du",
                    r"de\s+l\'",
                    r"de\s+la",
                    r"des",
                ]
            ),
            r"\s*$",
        ]
    ),
    group_name="__connector_section_to_parent",
)


def match_sections_to_parents(
    document_context: DocumentContext,
    contents: Sequence[ProtectedTagOrStr],
) -> list[ProtectedTagOrStr]:
    contents = list(contents)
    section_references = [
        tag for tag in contents if is_semantic_tag(tag, spec_in=[SectionReferenceSpec])
    ]

    for index, section_reference_tag in enumerate(contents):
        if not is_semantic_tag(section_reference_tag, spec_in=[SectionReferenceSpec]):
            continue
        parent_reference_tag = _search_parent_reference_tag(contents[index + 1 :])
        if parent_reference_tag is None:
            continue

        group_id = get_group_id(section_reference_tag)
        if group_id is not None:
            section_references_in_group = [
                tag for tag in section_references if get_group_id(tag) == group_id
            ]
        else:
            section_references_in_group = [section_reference_tag]

        for grouped_section_reference_tag in section_references_in_group:
            update_semantic_tag_data(
                SectionReferenceSpec,
                grouped_section_reference_tag,
                parent_reference=ensure_tag_id(document_context.id_counters, parent_reference_tag),
            )

    return contents


def _search_parent_reference_tag(
    next_siblings: Sequence[ProtectedTagOrStr],
) -> ProtectedTag | None:
    """
    Searches the parent reference of a section reference, given the elements following it in
    its container: a document or section reference, after connector words.

    For example, with :

        <a
            data-spec="section_reference"
        >
            l'article 5
        </a>
        du
        <a
            data-spec="section_reference"
        >
            présent arrêté
        </a>

    And given what follows `<article 5>`, this function will return `<présent arrêté>`.
    """
    connector = ""
    for element in next_siblings:
        if isinstance(element, str):
            connector += element
        elif not is_tag(element, tag_name_in=INLINE_TAG_TYPES):
            is_reference = is_semantic_tag(
                element, spec_in=[DocumentReferenceSpec, SectionReferenceSpec]
            )
            if is_reference and CONNECTOR_SECTION_TO_PARENT_NODE.pattern.match(connector):
                return element
            return None
    return None
