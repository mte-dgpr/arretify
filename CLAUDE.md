# Code style

## Naming

- **Functions start with a verb:** `parse_dates`, `render_date_regex_tree_match`,
  `get_string`, `make_regex_tree_splitter`, `is_semantic_tag`, and `_get_tag_character`
  rather than `_tag_character`. Regex tree node constructors are the exception: they are named
  after the node they build (`Sequence`, `Branching`, `Tag`).

## Data and functions

- **Dataclasses hold data, functions do the work:** a dataclass has fields only, and what
  operates on it is a module function taking it as an argument:
  `_slice_inline_content(content, start, end)`, not `content.slice(start, end)`. Exceptions
  are dunder methods (`BaseNode.__repr__`, `SemanticTagSpec.__post_init__`), properties and
  alternate constructors (`DocumentContext.from_session_context`).
