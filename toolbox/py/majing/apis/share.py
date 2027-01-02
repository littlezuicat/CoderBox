# -*- coding: utf-8 -*-
"""共享这台电脑、连别人的电脑、用分享码分享主机。"""
from majing.core import hostcheck, hosttransfer, lanbind, rdesk, sshhosts, sshserver_keys, wallmon


class ShareApi:
    def _host_transfer(self, fn, *args):
        try:
            return {"ok": True, **fn(*args)}
        except hosttransfer.TransferError as e:
            return {"ok": False, "error": str(e)}
        except Exception:
            # 不把分享码、密码或远端返回的原始内容放进错误消息和日志。
            return {"ok": False, "error": "分享失败，请检查网络和主机配置。"}

    def host_share_create(self, aliases):
        srv = self._share
        with srv._lock:
            if not srv.on or not srv.tunnel.public:
                return {"ok": False, "error": "尚未连上中转，请稍后重试。"}
        return self._host_transfer(srv.transfers.create, srv.tunnel, aliases)

    def host_share_status(self, ticket):
        return self._share.transfers.status(ticket)

    def host_share_discard(self, ticket):
        self._share.transfers.discard(ticket)

    def host_share_preview(self, code):
        return self._host_transfer(self._share.transfers.preview, code)

    def host_share_import(self, ticket, names=None):
        with self._key_lock:
            return self._host_transfer(self._share.transfers.accept, ticket, names)

    def host_share_lan_peers(self):
        """扫描同一路由器局域网内在线的码境设备，分享时可直接点一下丢过去。"""
        try:
            peers = lanbind.discover_peers(my_id=self._share.device_id(), timeout=0.65)
            self._lan_peers_cache = {p["id"]: p for p in peers}
            return {"ok": True, "peers": [{"id": p["id"], "name": p["name"]} for p in peers]}
        except Exception as e:                               # noqa: BLE001
            return {"ok": False, "error": str(e), "peers": []}

    def host_share_lan_push(self, peer_id, aliases, rename=None):
        """直接把选中的主机丢给同一路由器下的局域网设备（对方免确认自动接收）。"""
        try:
            hk = self._share._hostkey or sshserver_keys._host_key()
            hint = (getattr(self, "_lan_peers_cache", None) or {}).get(str(peer_id or "").strip())
            return lanbind.push_hosts(peer_id, aliases, hk, my_id=self._share.device_id(), peer_hint=hint, rename=rename if isinstance(rename, dict) else None)
        except lanbind.LanPushError as e:
            return {"ok": False, "error": str(e)}
        except Exception:
            return {"ok": False, "error": "发送失败，请确认两台电脑连着同一个路由器。"}

    def host_share_lan_undo(self, ticket):
        """撤销刚收到的那批主机：新增的删掉，改过的密码还原。"""
        try:
            r = lanbind.undo_push(ticket)
        except lanbind.LanPushError as e:
            return {"ok": False, "error": str(e)}
        except Exception:                                    # noqa: BLE001
            return {"ok": False, "error": "撤销失败，请检查本机 SSH 配置。"}
        self._emit("hosts:synced", {})
        return r

    def _on_lan_hosts(self, peer, saved, updated):
        self._emit("hosts:synced", {})
        self._emit("lan:received", {"from": peer.get("name") or "局域网设备", "saved": saved, "updated": updated, "undo": peer.get("undo") or ""})
        for alias in list(saved) + list(updated):
            self._thread(self._plugin_connect_host, alias)

    # --- 共享本机 SSH（别人连这台电脑）
    def _wake_window(self):
        """有连接授权请求时把窗口唤起（从托盘显示/最小化还原/置顶），避免用户错过授权弹窗。"""
        w = self._window
        if w is None:
            return
        cb = getattr(self, "_reveal_cb", None)
        if cb:
            try:
                cb()
            except Exception:                                # noqa: BLE001
                pass
        try:
            w.show()
        except Exception:                                    # noqa: BLE001
            pass
        try:
            self.win_front()
        except Exception:                                    # noqa: BLE001
            pass

    def _on_share_ask(self, req):
        self._emit("share:ask", req)
        self._thread(self._wake_window)

    def share_device_id(self):
        return {"ok": True, "id": self._share.device_id()}

    def share_info(self):
        return self._share.info()

    def share_open(self):
        """「开始共享」：别人可以连进来，直到点「结束共享」；每个人连上后各用一小时，密码用掉一次就换。"""
        return self._share.open_share()

    def share_close(self):
        return self._share.close_share()

    def share_respond(self, req_id, allow):
        return self._share.respond(req_id, bool(allow))

    def share_revoke(self, uid):
        """断开某个用户的全部连接并取消授权（成员也从名单里去掉），下次他再连要重新点允许。"""
        return self._share.revoke(uid) if str(uid or "").strip() else {"ok": False, "error": "没有指定用户。"}

    def share_member_add(self, uid):
        """把已经连上的人留成长期成员：随时能连，直到被移除。"""
        return self._share.add_member(uid)

    def share_member_risk(self):
        """加成员前要让用户知道的：这台电脑存着几台主机的密码（成员能开终端，都看得到）。"""
        return {"passwords": sum(1 for h in sshhosts.list_hosts() if h.get("has_password"))}

    def share_connect_cancel(self, code=""):
        """取消正在等待对方授权的共享连接申请。"""
        return sshhosts.cancel_share_connect(code)

    def rdesk_connect_share(self, code, alias="", password="", force_relay=False):
        """共享设备主控页一键连接（同时启动 SSH 与内嵌远程桌面）。"""
        if rdesk.is_being_controlled():
            return {"ok": False, "loopback": True, "error": "本机当前正被远程桌面控制，暂不允许远控其他主机（SSH 仍可正常使用）"}
        r = self.ssh_connect_share(code, alias, password)
        if not r.get("ok"):
            return r
        self._emit("ssh:sharestep", {"step": "rdesk"})
        rd = self.rdesk_open(r["alias"], bool(force_relay))
        if isinstance(rd, dict):
            if "share_mode" not in rd and r.get("share_mode"):
                rd["share_mode"] = r["share_mode"]
            if "temp_share" not in rd:
                rd["temp_share"] = bool(r.get("temp_share"))
        return {**r, "rdesk": rd}

    def ssh_connect_share(self, code, alias="", password="", old_alias=""):
        """主控连接共享设备（coderland -ssh <设备 ID>）：核对一次性密码，或等对方点允许 → 保存备注。"""
        try:
            r = sshhosts.connect_share(code, alias, password, on_step=lambda s: self._emit("ssh:sharestep", {"step": s}), old_alias=old_alias)
            if r and r.get("ok"):
                for a in {old_alias, r.get("alias")} - {None, ""}:
                    sshhosts.host_changed(a)
                    hostcheck.forget(a)
                    wallmon.wall.forget(a)
            return r
        except Exception as e:                               # noqa: BLE001
            return {"ok": False, "error": "连接失败：%s" % e}
