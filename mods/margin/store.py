"""Where Margin's documents live, as an interface.

A store holds documents; an agent backend (backend.py) talks about them.
The two are picked apart, so any store goes with any agent: the tab's
`store` prop picks the store (store_<name>.py, default local) and its
`backend` prop the agent. Another store (a remote document service) is one
more file, store_<name>.py, holding a Store subclass.

The document Margin shows is always a local file: what the person edits
and what a local agent edits with its own tools. A store that isn't local
fetches a working copy under DATA (Margin's folder, data/margin/docs/<store>/).

A store is made with (root, args): ROOT the folder the views list (for a
local store, the files under it), ARGS the store's own arguments (a remote
store's address). It runs with no agent and no driver: `margin.py docs`
makes one for each call.

  docs(query=None, limit=50) -> [entry]
                                the documents it holds: QUERY None lists them, newest
                                first; a string searches them, best first. An entry is
                                {ref, title, path?, updated?, author?, snippet?}: REF is
                                the store's id, which fetch takes; PATH the absolute
                                path when it is a local file; UPDATED ms since the
                                epoch; SNIPPET a line that matched
  fetch(ref) -> path            the document REF as a local file, its absolute path

Both raise LookupError when the store has no such thing, and may raise
anything else when the store can't be reached; `margin.py docs` says why.

Class attributes: name (as people read it).
"""
import importlib
import re


class Store:
    name = "Store"

    def __init__(self, root, args=()):
        self.root, self.args = root, list(args)

    def docs(self, query=None, limit=50):
        raise NotImplementedError

    def fetch(self, ref):
        raise NotImplementedError


def find_class(name):
    """The Store subclass in store_NAME.py. LookupError when there is no
    such store."""
    if not re.fullmatch(r"[a-z][a-z0-9_]*", name or ""):
        raise LookupError(f"no store {name!r}")
    try:
        mod = importlib.import_module(f"store_{name}")
    except ModuleNotFoundError as e:
        if e.name != f"store_{name}":
            raise
        raise LookupError(f"no store {name!r}") from None
    for v in vars(mod).values():
        if isinstance(v, type) and issubclass(v, Store) and v.__module__ == mod.__name__:
            return v
    raise LookupError(f"store_{name}.py has no Store")


def load(name, root, args=()):
    """The Store in store_NAME.py, made with ROOT and ARGS. LookupError
    when there is no such store."""
    store = find_class(name)(root, args)
    store.key = name
    return store
