# -*- coding: utf-8 -*-
"""主机与两端直连传输：和用户的 ~/.ssh/config 双向同步，密码加密保存，一把通用密钥配给所有主机，SFTP 直连收发文件。

- 主机列表 = ~/.ssh/config 里的 Host 条目（单个、不带通配符的）。本程序新增的条目前面有一行 “# 克劳德工具箱” 标记；
  改动只触及对应条目的 HostName/User/Port/IdentityFile 几行，其它内容原样保留，首次写入前备份成 config.bak-toolbox。
- 密码不写进 ssh config，单独加密存放（Windows DPAPI，见 sshconf._protect）；私钥是用户自己 ~/.ssh 里的文件。
- 通用密钥：~/.ssh/claude_toolbox_ed25519 和 .pub 两个文件，所有主机共用。
- 主机指纹单独记在应用自己的 known_hosts，首次连接信任并记录，之后指纹变了就拒绝。

实现分在 sshconf / sshconn / sshpool / sshkeys / sshfs / sshterm / sshsys / sshenv / sshshare / sshdesk 几个文件里（各自开头有说明），这里只是统一入口。
给这里的名字重新赋值（设置回调、测试打桩）会同步到实际用到它的模块，和没拆分时一样有效。"""
import sys

from majing.core import sshconf, sshconn, sshdesk, sshenv, sshfs, sshkeys, sshpool, sshshare, sshsys, sshterm
from majing.core import sshdesk_caller, sshdesk_linux, sshdesk_mac, sshdesk_way, sshdesk_win
from majing.core import sshfs_arc, sshfs_base, sshfs_edit, sshfs_list, sshfs_ops, sshfs_search, sshfs_winsearch, sshfs_xfer
from majing.core.sshconf import (  # noqa: F401
    KEY_NAME, MARK, _ALIAS, _HOST_RE, _KV_RE, _LOCK, _MATCH_RE, _RAW, _addrs_for,
    _at, _blocks, _check, _config_path, _data_dir, _expand, _fields, _find_key,
    _fmt, _hidden, _host_meta_path, _key_candidates, _known_hosts, _load_host_meta, _load_pool,
    _load_pw, _load_temp_shares, _norm_addrs, _old_pw_path, _patch_paramiko_names, _pool_path, _put_status, _pw_path,
    _read_lines, _save_host_meta, _save_temp_shares, _set_key, _status_path, _store_pool, _store_pw, _temp_shares_path,     _unquote, _write_lines, clear_password, get_password, is_internal, is_temp_share, key_path,
    list_hosts, load_os, load_status, mark_temp_share, put_os, save_host, set_identity, set_pinned, set_remark,
    ssh_dir, unmark_temp_share)
from majing.core.sshconn import (  # noqa: F401
    AuthError, BlockedError, JumpError, _JUMPING, _OS_CACHE,
    _TOFU, _connect_one, _drain, _explain, _jump_channel, _load_key, _params, _race,
    _run, _run_long, _run_stdin, _tag, _win_cmd, _trust_openssh_known_host, _winerr, check, connect,
    detect_os, find_share_host, is_share_relay, ordered_addrs, probe_all, share_state, share_until, tell_name_all, test)
from majing.core.sshkeys import (  # noqa: F401
    _PS, _PS_ADMIN, _SH, _SH_AKF, _install_pub, _lock_down, _my_sid, _ps_cmd, _pub_line,
    _verify_key, ensure_key, key_status, setup_key_all, setup_key_for)
from majing.core.sshpool import (  # noqa: F401
    NoSftp, _ALOCKS, _AUTOFIX, _CHAN_LIVE, _CHAN_MAX, _EXEC, _FIX_SFTP, _POOL, _PYPATH,
    _alias_lock, _alive, _auto_fix_sftp, _close_quiet, _drop, _emit_sftp, _give_back, _lease, _link_lost, _open_session,
    _session, _upgrade, delete_host, drop_exec, exec_client, fix_sftp, host_changed, on_route, on_session, on_sftp_progress, to_lan, far,
    err_text, py_paths, steady)
from majing.core.sshterm import (  # noqa: F401
    _TERMS, _TERM_RINGS, _TermCodec, _remote_encoding, term_close, term_close_alias, term_follow_env, term_input, term_open, term_recent_outputs,
    term_resize)
from majing.core.sshdesk import (  # noqa: F401
    _CALLER_AVATAR_CACHE, _MAC_APP_FIND, _MAC_INSTALL, _WIN_AGENT_CACHE, _WIN_REV_CS_PS, _check_remote_loopback_file, _deploy_win_agent,
    _file_sha256, _http_post_via_ssh_tunnel, _launch_linux_rdesk_hud, _launch_mac_rdesk_hud, _local_caller_avatar_rgb, _local_caller_identity, _setup_remote_mac, _sftp_put_fast, _spawn_win_rev_fallback,
    _try_win_agent_fast_prep, _win_to_sftp_path, _write_remote_win_incoming, open_remote_desktop, setup_remote_desktop, warmup_remote_desktop)
from majing.core.sshfs import (  # noqa: F401
    BYTES_LIMIT, Cancelled, ClipSource, EDIT_LIMIT, NeedInplace, READ_CHUNK, SaveConflict, TRASH_LIMIT, _ARC_EXT,
    _Meter, _PY_UNZIP, _PY_ZIP, _SAVE_LOCKS, _SAVE_TAG, _SAVE_TMP, _SKIP_DIRS, _TRASH_WALK_MAX, _arc_kind,
    _bad_name, _bad_old, _check_rev, _cp_sftp, _decode_text, _extract_script, _fs_op, _keep_local, _link_targets, _mkdirs,
    _put_verified, _q, _quote_path, _read_all, _remote_exists, _replace_via_tmp, _rev, _rm_rf, _safe_write,
    _save_lock, _save_result, _trash_dirs, _tree_size, _unique_local, _unique_remote, _write_inplace, download,
    fs_arc_list, fs_archive, fs_copy, fs_delete, fs_extract, fs_find_module, fs_list, fs_mkdir, fs_move_paths, fs_move_to, fs_read_bytes, fs_read_image,
    fs_read_text, fs_remove_path, fs_rename, fs_rename_path, fs_restore, fs_rm_paths, fs_search_files, fs_search_text, fs_symlink, fs_tail,
    fs_stat, fs_trash, fs_write_bytes, fs_write_text, upload)
from majing.core.sshsys import (  # noqa: F401
    CONTAINER_DISK_BYTES, CONTAINER_GPU_DISK_BYTES, _SYS_DARWIN, _SYS_LINUX, _SYS_WIN, _fnum, _num_or, os_brief, sysinfo)
from majing.core.sshenv import enter_line, env_info, run_line, set_env  # noqa: F401
from majing.core.sshshare import (  # noqa: F401
    _SHARE_FINISH_LOCK, _SHARE_WAITS, _SHARE_WAIT_LOCK, _query_share_mode, cancel_share_connect, cleanup_temp_shares, connect_share, desk_bye, desk_watch, disconnect_temp_share)

# 拆出去的子文件也要列在这里，不然给这里的名字赋值传不到它们
_PARTS = (sshconf, sshconn, sshkeys, sshpool, sshterm, sshsys, sshenv, sshshare,
          sshdesk, sshdesk_way, sshdesk_win, sshdesk_linux, sshdesk_mac, sshdesk_caller,
          sshfs, sshfs_base, sshfs_list, sshfs_ops, sshfs_arc, sshfs_edit, sshfs_search, sshfs_winsearch, sshfs_xfer)


class _Entry(type(sys)):
    def __setattr__(self, name, value):
        for m in _PARTS:
            if name in vars(m):
                setattr(m, name, value)
        super().__setattr__(name, value)


sys.modules[__name__].__class__ = _Entry
