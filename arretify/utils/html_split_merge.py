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
from dataclasses import dataclass
from dataclasses import replace as dataclass_replace
from typing import Literal, Sequence, Tuple

from arretify.regex_utils import MatchProxy, PatternProxy
from arretify.regex_utils.regex_tree.types import (
    BranchingNode,
    GroupNode,
    LiteralNode,
    Node,
    RegexTreeMatch,
    RegexTreeMatchFlow,
    RepeatNode,
    SequenceNode,
)
from arretify.types import ProtectedTagOrStr
from arretify.utils.html import INLINE_TAG_TYPES, is_tag
from arretify.utils.split_merge import (
    Probe,
    RawSplit,
    SplitMatch,
    Splitter,
    make_while_splitter,
    merge_splitted_elements,
    split_and_map_elements,
    split_elements,
)
from arretify.utils.strings import merge_strings


# -------------------- Split / merge for html -------------------- #
def pick_if_inline_tag_followed_by_match(
    is_matching: Probe[ProtectedTagOrStr],
) -> Probe[ProtectedTagOrStr]:
    """
    Builds a function that returns True for an inline tag,
    only if it is followed by an element that matches the provided `is_matching` function.
    For other elements, it will return the result of the `is_matching` function directly.

    For example :

    >>> elements = [
    ...     "Hello",
    ...     Tag(type="br"),
    ...     "World",
    ...     Tag(type="br"),
    ...     Tag(type="other_type"),
    ... ]
    >>> def is_string(elements: Sequence[ProtectedTagOrStr], index: int) -> bool:
    ...     return isinstance(elements[index], str)
    >>> probe = pick_if_inline_tag_followed_by_match(is_string)
    >>> probe(elements, 0) # -> directly calls `is_string`
    True
    >>> probe(elements, 1) # -> calls `is_string` on the next element
    True
    >>> probe(elements, 3) # -> calls `is_string` on the next element
    False
    """

    def _pick_inline_tags_probe(elements: Sequence[ProtectedTagOrStr], index: int) -> bool:
        for next_index, next_element in enumerate(elements[index:], start=index):
            if is_tag(next_element, tag_name_in=INLINE_TAG_TYPES):
                continue
            else:
                return is_matching(elements, next_index)
        return False

    return _pick_inline_tags_probe


def pick_string(
    probe: Probe[ProtectedTagOrStr],
) -> Probe[ProtectedTagOrStr]:
    def _string_probe(elements: Sequence[ProtectedTagOrStr], index: int) -> bool:
        element = elements[index]
        if isinstance(element, str):
            return probe(elements, index)
        return False

    return _string_probe


group_strings_splitter = make_while_splitter(
    pick_string(lambda elements, index: True),
    pick_string(lambda elements, index: True),
)
"""
Splitter to enable grouping of string elements.
"""


group_strings_and_inline_tags_splitter: Splitter[ProtectedTagOrStr, Sequence[ProtectedTagOrStr]] = (
    make_while_splitter(
        pick_string(lambda elements, index: True),
        pick_if_inline_tag_followed_by_match(pick_string(lambda elements, index: True)),
    )
)
"""
Splitter to enable grouping of string elements and inline tags,
when these are preceded and followed by strings.
"""


def recombine_strings(
    contents: Sequence[ProtectedTagOrStr], separator: str = ""
) -> list[ProtectedTagOrStr]:
    """
    Groups and recombines consecutive string elements in `contents` into single string elements.
    """
    return split_and_map_elements(
        contents,
        group_strings_splitter,
        lambda elements: merge_strings(elements, separator=separator),
    )


# -------------------- Inline content -------------------- #
@dataclass(frozen=True)
class _InlineContent:
    """
    Elements together with the text a pattern is matched against. Example:

    >>> _create_inline_content(["Hello ", <br/>, " World"])
    _InlineContent(
        elements=["Hello", <br/>, " World"], text="Hello World", text_offsets=[0, 5, 5]
    )
    """

    elements: list[ProtectedTagOrStr]
    text: str

    text_offsets: list[int]
    """
    For each element, the offset in `text` where it starts. An inline tag reads as nothing, so
    it has the same offset as the element after it: `<br/>` and `" World"` both start at 5
    above.
    """


def _create_inline_content(elements: Sequence[ProtectedTagOrStr]) -> _InlineContent:
    # The inline content keeps the trimmed elements, so that they always slice the same way as
    # the text.
    trimmed_elements = _trim_double_spaces_around_inline_tags(elements)
    text_offsets: list[int] = []
    text = ""
    for element in trimmed_elements:
        text_offsets.append(len(text))
        # The one place deciding how an element reads in the text.
        if isinstance(element, str):
            text += element
    return _InlineContent(trimmed_elements, text, text_offsets)


def _trim_double_spaces_around_inline_tags(
    elements: Sequence[ProtectedTagOrStr],
) -> list[ProtectedTagOrStr]:
    """
    Trims spaces in string elements before and after an inline tag in order
    to avoid double spaces. Example:

    >>> _trim_double_spaces_around_inline_tags(["Hello ", <br/>, " World"])
    ["Hello", <br/>, " World"]
    """
    elements = list(elements)
    for i, element in enumerate(elements):
        if not is_tag(element, tag_name_in=INLINE_TAG_TYPES) or i == 0:
            continue

        previous_element = elements[i - 1]
        if not isinstance(previous_element, str):
            continue

        next_string_element_index = i + 1
        while next_string_element_index < len(elements) and not isinstance(
            elements[next_string_element_index], str
        ):
            next_string_element_index += 1
        if next_string_element_index >= len(elements):
            continue
        next_string_element = elements[next_string_element_index]
        assert isinstance(next_string_element, str)

        if previous_element.endswith(" ") and next_string_element.startswith(" "):
            elements[i - 1] = previous_element.rstrip()
    return elements


def _slice_inline_content(
    inline_content: _InlineContent, start: int, end: int
) -> Tuple[_InlineContent, _InlineContent, _InlineContent]:
    """
    Cuts the inline content into what is before, between and after the offsets `start` and
    `end` (exclusive) in its `text`, elements and text at once: a match's offsets in the text
    give its elements directly. Inline tags at `start` or `end` stay out of the middle part.
    Example:

    >>> inline_content = _create_inline_content(["Hello", <br/>, "World"])
    >>> inline_content.text[2:7]
    "lloWo"
    >>> [
    ...     sliced_inline_content.elements
    ...     for sliced_inline_content in _slice_inline_content(inline_content, 2, 7)
    ... ]
    [["He"], ["llo", <br/>, "Wo"], ["rld"]]
    """
    before_inline_content, rest_inline_content = _cut_inline_content(
        inline_content, start, inline_tags_at_offset="before"
    )
    match_inline_content, after_inline_content = _cut_inline_content(
        rest_inline_content, end - start, inline_tags_at_offset="after"
    )
    return before_inline_content, match_inline_content, after_inline_content


def _cut_inline_content(
    inline_content: _InlineContent,
    text_offset: int,
    inline_tags_at_offset: Literal["before", "after"],
) -> Tuple[_InlineContent, _InlineContent]:
    # An element's length is the gap to the next element's start, so the cut never looks at
    # element types.
    before_elements: list[ProtectedTagOrStr] = []
    before_text_offsets: list[int] = []
    after_elements: list[ProtectedTagOrStr] = []
    after_text_offsets: list[int] = []
    element_ends = inline_content.text_offsets[1:] + [len(inline_content.text)]
    for element, element_start, element_end in zip(
        inline_content.elements, inline_content.text_offsets, element_ends
    ):
        if element_start < text_offset < element_end:
            # Across the offset: a string, the only element longer than one character.
            assert isinstance(element, str)
            before_elements.append(element[: text_offset - element_start])
            before_text_offsets.append(element_start)
            after_elements.append(element[text_offset - element_start :])
            after_text_offsets.append(0)
            continue

        if element_start == element_end == text_offset:
            # Reads as nothing (an inline tag), right at the offset.
            is_before = inline_tags_at_offset == "before"
        else:
            is_before = element_end <= text_offset

        if is_before:
            before_elements.append(element)
            before_text_offsets.append(element_start)
        else:
            after_elements.append(element)
            after_text_offsets.append(element_start - text_offset)

    return (
        _InlineContent(before_elements, inline_content.text[:text_offset], before_text_offsets),
        _InlineContent(after_elements, inline_content.text[text_offset:], after_text_offsets),
    )


@dataclass(frozen=True)
class PatternSplitterMatch:
    elements: Sequence[ProtectedTagOrStr]
    match_proxy: MatchProxy


def make_pattern_splitter_ignoring_inline_tags(
    pattern: PatternProxy,
) -> Splitter[ProtectedTagOrStr, PatternSplitterMatch]:
    """
    Splits elements at the first match of `pattern` in inline content: strings and the inline
    tags between them.
    """

    def _splitter(
        elements: Sequence[ProtectedTagOrStr],
    ) -> RawSplit[ProtectedTagOrStr, PatternSplitterMatch] | None:
        grouped_strings = split_elements(elements, group_strings_and_inline_tags_splitter)

        for i, splitted_element in enumerate(grouped_strings):
            if not isinstance(splitted_element, SplitMatch):
                continue

            inline_content = _create_inline_content(splitted_element.value)
            match_proxy = pattern.search(inline_content.text)
            if not match_proxy:
                continue

            before_inline_content, match_inline_content, after_inline_content = (
                _slice_inline_content(inline_content, match_proxy.start(), match_proxy.end())
            )
            return (
                merge_splitted_elements(grouped_strings[:i]) + before_inline_content.elements,
                PatternSplitterMatch(
                    elements=match_inline_content.elements, match_proxy=match_proxy
                ),
                after_inline_content.elements + merge_splitted_elements(grouped_strings[i + 1 :]),
            )
        return None

    return _splitter


# -------------------- Regex tree matching -------------------- #
class NoMatch(Exception):
    """
    Enables the algorithm to break out of the current branch and try the next one.
    """


def make_regex_tree_splitter(
    node: GroupNode,
) -> Splitter[ProtectedTagOrStr, RegexTreeMatch]:
    """
    Splits a list of elements based on a regex tree node.
    """
    pattern_splitter = make_pattern_splitter_ignoring_inline_tags(node.pattern)

    def _splitter(
        elements: Sequence[ProtectedTagOrStr],
    ) -> RawSplit[ProtectedTagOrStr, RegexTreeMatch] | None:
        split = pattern_splitter(elements)
        if not split:
            return None
        before, match, after = split
        # The match's elements are already trimmed, so they read as the same text again.
        return before, regex_tree_match(match.elements, node), after

    return _splitter


def regex_tree_match(elements: Sequence[ProtectedTagOrStr], node: GroupNode) -> RegexTreeMatch:
    grouped_strings = split_elements(elements, group_strings_and_inline_tags_splitter)
    try:
        if len(grouped_strings) != 1 or not isinstance(grouped_strings[0], SplitMatch):
            raise NoMatch()
        return _match_group(_create_inline_content(grouped_strings[0].value), node)
    except NoMatch:
        raise ValueError("No match found for the provided regex tree node.")


def _match_group(inline_content: _InlineContent, node: GroupNode) -> RegexTreeMatch:
    group = RegexTreeMatch(
        children=[],
        group_name=node.group_name,
        match_dict=dict(),
    )
    return dataclass_replace(
        group,
        children=list(_regex_tree_match_recursive(inline_content, node.child, group)),
    )


def _regex_tree_match_recursive(
    inline_content: _InlineContent,
    node: Node,
    current_group: RegexTreeMatch,
) -> RegexTreeMatchFlow:
    # For BranchingNode, we can't use `pattern` to match the string,
    # we have to try each child until we find a match.
    if isinstance(node, BranchingNode):
        for child in node.children.values():
            try:
                children_results = list(
                    _regex_tree_match_recursive(inline_content, child, current_group)
                )
            except NoMatch:
                continue
            # Yield and return on first match
            yield from children_results
            return
        else:
            raise NoMatch()

    elif isinstance(node, GroupNode):
        yield _match_group(inline_content, node)
        return

    # For other nodes, there is no problem using `pattern`.
    # A node matches no elements at all, even with a pattern accepting an empty string.
    if not inline_content.elements:
        raise NoMatch()
    match_proxy = node.pattern.fullmatch(inline_content.text)
    if not match_proxy:
        raise NoMatch()

    if isinstance(node, LiteralNode):
        # Remove None values from the match_dict
        current_group.match_dict.update(
            {
                group_name: value
                for group_name, value in match_proxy.groupdict().items()
                if value is not None
            }
        )
        yield from inline_content.elements

    elif isinstance(node, RepeatNode):
        # Each match of the child's pattern is one repetition, the text between them separators.
        yield from _match_children_at_text_offsets(
            inline_content,
            [
                (node.child, child_match_proxy.start(), child_match_proxy.end())
                for child_match_proxy in node.child.pattern.finditer(inline_content.text)
            ],
            current_group,
        )

    elif isinstance(node, SequenceNode):
        # Each child is a named group of the sequence's pattern.
        yield from _match_children_at_text_offsets(
            inline_content,
            [
                (
                    node.children[group_name],
                    match_proxy.start(group_name),
                    match_proxy.end(group_name),
                )
                for group_name in sorted(match_proxy.groupdict(), key=match_proxy.start)
            ],
            current_group,
        )

    else:
        raise RuntimeError(f"unexpected node type: {node}")


def _match_children_at_text_offsets(
    inline_content: _InlineContent,
    children_with_text_offsets: list[Tuple[Node, int, int]],
    current_group: RegexTreeMatch,
) -> RegexTreeMatchFlow:
    """
    Matches each child node against the part of the inline content between its start and end
    offsets in `text`, given in order. The elements around them are kept as they are.
    """
    rest_inline_content, rest_text_offset = inline_content, 0
    for child_node, child_text_start, child_text_end in children_with_text_offsets:
        before_inline_content, child_inline_content, rest_inline_content = _slice_inline_content(
            rest_inline_content,
            child_text_start - rest_text_offset,
            child_text_end - rest_text_offset,
        )
        rest_text_offset = child_text_end
        yield from before_inline_content.elements
        # A child matching an empty string, e.g. an optional one, is left out.
        if child_inline_content.elements:
            yield from _regex_tree_match_recursive(child_inline_content, child_node, current_group)
    yield from rest_inline_content.elements
