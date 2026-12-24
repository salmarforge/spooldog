"""The print library, in parts by subject. The rest of the app imports from here.

  library_read.py     Library paths: where one leads, what may be written, and reading files, also inside packs
  library_photos.py   Reference photos: the pictures kept beside a model or project
  library_changes.py  Changes to the files: uploads, the 30-day trash, and renaming a project
  library_index.py    The index of the whole library, its extra sources, and the thread that keeps it current
  library_list.py     What one folder or pack holds
  library_search.py   Looking through the index: recent files, counts, search and the library grid
  library_filing.py   Filing uploads: suggestions, learned rules, undo, and the pass that files by itself

A part imports only from parts above it in this list; nothing outside imports a part.
"""
import facade
import tags
import library_read
import library_photos
import library_changes
import library_index
import library_list
import library_search
import library_filing
from config import FILER_ON, ROOT, ValidationError
from store import QUEUE_STORE
from library_read import (
    INDEX_WAKE, TAR_EXT, UNPACK_KEEP, VIDEO_TYPES, archive_index, archive_tree, assert_writable, file_kind, fs_lock,
    gcode_chunks, gcode_facts, gcode_size, gcode_head_tail, is_protected, iter_member, path_exists, read_bytes, read_head, read_member, resolve,
    unpacked, version_of,
)
from library_photos import ref_dir, refs_add, refs_bundle, refs_delete, refs_list
from library_changes import (
    _protected_tree, delete_file, delete_folder, in_print_queue, no_write, rename_project, repath, save_upload,
    trash_purge, undelete_file, why_not_deletable, write_state,
)
from library_index import (
    _walk, build_index, get_index, indexer, IndexSnapshot, path_deleted, path_restored, paths_moved, source_dropped,
    source_renamed, sources_changed,
)
from library_list import categories, list_dir
from library_search import GRID_PRINTED, GRID_SORTS, grid, library_counts, recent, search
from library_filing import (
    FILING_ABOUT, _inner_names, _library_names, filer_loop, filer_pass, filing_places, filing_try, learn_rule, learned_rules,
    upload_file, upload_undo, uploads,
)

facade.join(__name__, (
    library_read, library_photos, library_changes, library_index, library_list, library_search, library_filing,
))
