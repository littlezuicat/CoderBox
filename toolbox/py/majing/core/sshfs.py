# -*- coding: utf-8 -*-
"""远程文件：列目录、增删改移、安全保存、搜索、压缩解压、上传下载。
对外统一从 majing.core.sshhosts 引用。

这个文件只是出口。代码在 sshfs_base（公用底子）、sshfs_list（列目录）、sshfs_ops（增删改移、回收站）、sshfs_arc（压缩包）、sshfs_edit（读写内容）、
sshfs_search（搜索）、sshfs_xfer（上传下载）；测试要替换某个函数或常量时，替换它所在的那个文件里的。"""
from .sshfs_base import CantShow, _agent, _bad_name, _fs_op, _remote_exists, _rm_rf, _unique_remote  # noqa: F401
from .sshfs_list import _link_targets, _listdir, fs_find_module, fs_list  # noqa: F401
from .sshfs_ops import (  # noqa: F401
    TRASH_LIMIT, _TRASH_WALK_MAX, _cp_sftp, _mkdirs, _quote_path, _tops, _trash_dirs, _tree_size, fs_copy,
    fs_delete, fs_mkdir, fs_move_paths, fs_move_to, fs_rename, fs_restore, fs_rm_paths, fs_symlink, fs_trash,
)
from .sshfs_arc import _ARC_EXT, _PY_UNZIP, _PY_ZIP, _arc_kind, _extract_script, _q, _tar_rows, fs_arc_list, fs_archive, fs_extract  # noqa: F401
from .sshfs_edit import (  # noqa: F401
    BYTES_LIMIT, EDIT_LIMIT, NeedInplace, READ_CHUNK, SaveConflict, _SAVE_LOCKS, _SAVE_TAG, _SAVE_TMP, _check_rev, _decode_text, _keep_local,
    _put_verified, _read_all, _replace_via_tmp, _rev, _safe_write, _save_lock, _save_result, _write_inplace, fs_read_bytes, fs_read_image,
    fs_read_text, fs_remove_path, fs_rename_path, fs_stat, fs_tail, fs_write_bytes, fs_write_text,
)
from .sshfs_search import _SKIP_DIRS, _search_prep, fs_search_files, fs_search_text  # noqa: F401
from .sshfs_xfer import Cancelled, ClipSource, _Meter, _unique_local, download, upload  # noqa: F401
