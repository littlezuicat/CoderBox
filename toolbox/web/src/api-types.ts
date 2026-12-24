// 由 tools/gen_api_types.py 从 py/api.py 生成，不要手改。
/* eslint-disable */
export interface Api {
  /** 弹出选图片对话框，选好就上传当头像。 */
  account_avatar_pick(): Promise<any>
  account_cancel(): Promise<any>
  /** 发验证码。kind 是 phone 或 email。 */
  account_code_send(kind: any, target: any): Promise<any>
  /** 验证码登录；没有账号就自动建一个。 */
  account_code_signin(kind: any, target: any, code: any): Promise<any>
  account_detail(): Promise<any>
  /** 退出登录时可以从本机删掉的主机：[{alias, name}]。 */
  account_leaving(): Promise<any>
  /** 把手机号或邮箱绑到当前账号（已有的会换掉）。 */
  account_link(kind: any, target: any, code: any): Promise<any>
  /** 没登录时的名字：给了 name 就改成它，没给就随机换一个。 */
  account_nickname(name?: any): Promise<any>
  /** 服务器现在开着哪些登录方式：{phone, email, coderland, github, google}。 */
  account_providers(): Promise<any>
  account_register(username: any, password: any): Promise<any>
  account_set_bio(bio: any): Promise<any>
  account_set_password(old: any, new_: any): Promise<any>
  account_set_username(name: any): Promise<any>
  account_signin(username: any, password: any): Promise<any>
  account_status(): Promise<any>
  /** 退出登录。wipe：把账号里的主机从本机删掉（云端还在）。返回里 left / jumps 是没删的，keys 是免密登录没撤成的。 */
  account_unbind(wipe?: boolean): Promise<any>
  account_unlink(kind: any): Promise<any>
  /** 在浏览器里授权：provider 是 coderland / github / google，bind 表示绑到当前账号。结果通过 account:event 推给前端。 */
  account_web(provider: any, bind?: boolean): Promise<any>
  /** VS Code 的右键菜单要读剪贴板（判断“粘贴”能不能点），WebView2 会为此弹“想要查看复制到剪贴板的文本和图像”。 */
  allow_clipboard_read(): Promise<any>
  app_info(): Promise<any>
  autostart_get(): Promise<any>
  autostart_set(enable: any): Promise<any>
  /** 正在进行的任务。share=False 只看本机自己的任务（PPT/转换/传文件等），不管别人是否连着这台电脑。 */
  busy_text(share?: boolean): Promise<any>
  /** 远程桌面剪贴板同步：本机剪贴板变了（计数和 since 不同）才带回文本或图片。 */
  clip_poll(since?: any): Promise<any>
  /** 远程桌面剪贴板同步：把被控端复制的文本写进本机剪贴板。 */
  clip_set(text: any): Promise<any>
  /** 远程桌面剪贴板同步：把被控端复制的图片（PNG/RGBA）写进本机剪贴板。 */
  clip_set_image(kind: any, data_b64: any, width?: number, height?: number): Promise<any>
  /** items: [{path, kind, target}]；replace：上一次生成的输出路径（重新转换前删掉） */
  convert_start(items: any, quality?: string, vscale?: string, iscale?: string, replace?: any): Promise<any>
  convert_stop(): Promise<any>
  convert_targets(): Promise<any>
  devsec_avail(): Promise<any>
  devsec_dns(): Promise<any>
  devsec_exit_ips(): Promise<any>
  /** 一键修复 DNS / WebRTC 泄露（改本机 Clash Verge 的配置，会先备份）。 */
  devsec_fix(kind: any): Promise<any>
  devsec_geoip(ip: any): Promise<any>
  devsec_risk(ip: any): Promise<any>
  /** 所有输出（PPT 定图、格式转换、SSH 下载、导出密钥）默认存到这里：设置里改过就用设置的，否则是系统的“下载”文件夹。 */
  download_dir(): Promise<any>
  download_dir_info(): Promise<any>
  download_dir_pick(): Promise<any>
  download_dir_reset(): Promise<any>
  /** 正在拖出，或刚拖完不久：窗口收到的 drop 要忽略（不然拖出去又落回自己窗口，输出文件会被当成新输入）。 */
  drag_active(): Promise<any>
  ff_download(): Promise<any>
  ff_status(): Promise<any>
  /** 把路径变成 [{path,name,size,kind}]；文件夹展开一层（快传里递归）。kind: ppt / media / any */
  file_info(paths: any, kind?: string): Promise<any>
  /** 采样一次所有已连接的主机，结果走 gpu:sample 事件推给界面。同一时间只跑一轮；窗口缩到托盘或最小化时不采。 */
  gpu_sample_now(): Promise<any>
  /** 拿最近一次的采样结果（各主机）。 */
  gpu_state(): Promise<any>
  /** 刷新正在查看的主机的 W&B 训练进度。 */
  gpu_training_now(alias: any): Promise<any>
  /** 用户答了这几台本机主机要不要同步到云端；选了只留在本机的以后不再问。 */
  host_sync_choose(aliases: any, up: any): Promise<any>
  host_sync_now(): Promise<any>
  /** 本机有、账号里没有、还没问过用户的主机：[{alias, name}]。 */
  host_sync_pending(): Promise<any>
  installer_exit(): Promise<any>
  installer_launch(exe: any): Promise<any>
  installer_pick_dir(cur?: string): Promise<any>
  installer_run(opts: any): Promise<any>
  installer_state(): Promise<any>
  log_info(): Promise<any>
  /** 前端把 JS 报错/警告交给后端写日志（源码版看 logs\debug.log）。 */
  log_js(level: any, msg: any): Promise<any>
  log_open(): Promise<any>
  /** 切换调试日志：off / debug，立即生效。 */
  log_set_level(level: any): Promise<any>
  /** 把最近的日志（已打码）上传到服务器。需要登录；点按钮才上传。 */
  log_upload(): Promise<any>
  /** 用系统默认程序打开文件，或直接打开文件夹（带多级兜底）。 */
  open_path(path: any): Promise<any>
  open_url(url: any): Promise<any>
  /** 用本机的 VS Code（Remote-SSH 扩展）打开这台主机：`code --folder-uri vscode-remote://ssh-remote+别名/路径`。 */
  open_vscode(alias: any, path?: string): Promise<any>
  /** 任务完成后把 PDF 拉到本地，返回路径 */
  paperdl_download(job_id: any, save_dir?: any): Promise<any>
  /** 服务健康检查：返回 {ok, jobs, pending} */
  paperdl_health(): Promise<any>
  /** 在资源管理器中定位到某篇 PDF */
  paperdl_open_file(path: any): Promise<any>
  /** 打开论文保存目录 */
  paperdl_open_folder(): Promise<any>
  /** 按文章名检索：S2 检索 + 出版商分类（ieee/elsevier/springer/…） */
  paperdl_search(title: any, limit?: number): Promise<any>
  /** 任务状态：pending / running / done / failed */
  paperdl_status(job_id: any): Promise<any>
  /** 建下载任务，返回 job_id */
  paperdl_submit(doi?: any, title?: any): Promise<any>
  pdf_fix_start(files: any, opts?: any): Promise<any>
  pdf_fix_stop(): Promise<any>
  /** 批量预检 PDF：返回 {path: {ok, pages, fixed, encrypted, error?}}，避免对已修复文件重复处理。 */
  pdf_inspect(paths: any): Promise<any>
  pick_files(kind?: string): Promise<any>
  pick_folder(): Promise<any>
  ppt_detect(): Promise<any>
  ppt_start(files: any, opts: any): Promise<any>
  ppt_stop(): Promise<any>
  /** 关闭指定主机的远程桌面通道与独立窗口（保留主机在主机列表，不删除配置与密钥）。 */
  rdesk_close(alias: any, stop_remote?: boolean, disconnect_temp?: boolean): Promise<any>
  rdesk_close_window(alias: any): Promise<any>
  /** 共享设备主控页一键连接（同时启动 SSH 与内嵌远程桌面）。 */
  rdesk_connect_share(code: any, alias?: string, password?: string, force_relay?: boolean): Promise<any>
  rdesk_get_win_session(alias: any): Promise<any>
  /** Windows 远程桌面激活聚焦时挂接低级键盘钩子（WH_KEYBOARD_LL），仅拦截系统保留组合键（Win+E/R/D/Tab/X/I/方向键、Alt+Tab、Alt+Esc、Ctrl+Esc、PrintScreen 等）转发给远端桌面，避免误触发本机资源管理器/开始菜单；普通打字与中文输入法完全不经过钩子。 */
  rdesk_kbd_grab(on: any): Promise<any>
  rdesk_mac_perms(): Promise<any>
  /** 对主机列表里任意一台带有图形桌面环境的已授权主机一键打开内置远程桌面。 */
  rdesk_open(alias: any, force_relay?: boolean, reconnect?: boolean): Promise<any>
  rdesk_open_mac_privacy(kind?: string): Promise<any>
  /** 在独立原生窗口中弹出远程桌面（带码境图标），若已存在则聚焦并刷新会话。 */
  rdesk_open_window(alias: any, session_info?: any): Promise<any>
  /** 给对方电脑一键装好（或更新、启动）码境工具箱，再打开远程桌面。 */
  rdesk_setup(alias: any): Promise<any>
  /** 把这台主机的原版远控窗口拿到最前面。 */
  rdesk_show(alias: any): Promise<any>
  rdesk_update_win_session(alias: any, patch?: any): Promise<any>
  /** 切换独立远程桌面窗口的全屏状态。 */
  rdesk_win_fullscreen(alias: any, on: any): Promise<any>
  reveal(path: any): Promise<any>
  /** Win11：把系统标题栏染成和页面同色；macOS：切换原生 NSWindow 深浅色外观（'system' 清除显式锁定以真正跟随系统）。 */
  set_titlebar(mode: any): Promise<any>
  settings_set(key: any, value: any): Promise<any>
  share_close(): Promise<any>
  /** 取消正在等待对方授权的共享连接申请。 */
  share_connect_cancel(code?: string): Promise<any>
  share_device_id(): Promise<any>
  share_info(): Promise<any>
  /** 把已经连上的人留成长期成员：随时能连，直到被移除。 */
  share_member_add(uid: any): Promise<any>
  /** 加成员前要让用户知道的：这台电脑登没登录账号、存着几台主机的密码（成员能开终端，都看得到）。 */
  share_member_risk(): Promise<any>
  /** 「开始共享」：别人可以连进来，直到点「结束共享」；每个人连上后各用一小时，密码用掉一次就换。 */
  share_open(): Promise<any>
  share_respond(req_id: any, allow: any): Promise<any>
  /** 断开某个用户的全部连接并取消授权（成员也从名单里去掉），下次他再连要重新点允许。 */
  share_revoke(uid: any): Promise<any>
  /** 压缩包里有哪些文件：items 每项是 [名字, 大小, 是不是文件夹]。 */
  ssh_arc_list(alias: any, path: any): Promise<any>
  /** 右键“压缩”：在服务器上把所选压成 zip 或 tar.gz。 */
  ssh_archive(alias: any, parent: any, names: any, kind?: string): Promise<any>
  ssh_cancel(): Promise<any>
  /** 测一台主机。auto=True：界面定时复测，窗口看不见时不测，看得见时按 hostcheck 的规则复用连接、失败退避。 */
  ssh_check(alias: any, auto?: boolean): Promise<any>
  /** “复制”服务器上的文件到 Windows 剪贴板：只在剪贴板上放一份“虚拟文件”清单（vclip），本机什么都不下载； */
  ssh_clip_copy(alias: any, items: any): Promise<any>
  /** 主控连接共享设备（coderland -ssh <ID或用户名>）：校验码境登录 → 请求对方点击允许（或并行密码直连）→ 保存备注 → 自动配置密钥。 */
  ssh_connect_share(code: any, alias?: string, password?: string): Promise<any>
  ssh_cp(alias: any, parent: any, names: any, dest: any): Promise<any>
  /** 读一次训练记下的全部数值；more=True 表示还没读完，接着再调；rev 没变只回 same。view = 横轴、分多少段、只要哪个指标、放大的范围。 */
  ssh_curve_read(alias: any, path: any, rev?: string, view?: any): Promise<any>
  /** 「曲线」里能选的训练：正在跑的，加上打开的文件夹里找到的 W&B 本地记录。只读。 */
  ssh_curve_runs(alias: any, root?: string): Promise<any>
  ssh_delete(alias: any): Promise<any>
  /** 批量删除多台主机，并触发多端云同步。 */
  ssh_delete_batch(aliases: any): Promise<any>
  ssh_download(alias: any, items: any): Promise<any>
  /** 把服务器上选中的文件从窗口里拖出去（拖到资源管理器/桌面）：虚拟文件，拖的时候不下载，放下的那一刻系统才来读，资源管理器自己出进度框。 */
  ssh_drag(alias: any, items: any): Promise<any>
  /** 主机的环境：有哪些 conda 环境、现在用哪个。只读。 */
  ssh_env(alias: any): Promise<any>
  ssh_exe(): Promise<any>
  /** 右键“解压”：在服务器上解 zip/tar/7z/rar 等（默认解到同名新文件夹，不覆盖）。 */
  ssh_extract(alias: any, parent: any, names: any, here?: boolean): Promise<any>
  /** 编辑器代码跳转用：在 roots 里依次找 Python 模块的源文件。 */
  ssh_find_module(alias: any, roots: any, parts: any): Promise<any>
  /** 主机列表（和 ~/.ssh/config 同步）+ 通用密钥状态 + “自动配置密钥”开关。 */
  ssh_hosts(): Promise<any>
  /** 列目录。deep：顺带把下一层子文件夹也读好，读到后推 fs:sub {alias, dirs}。 */
  ssh_ls(alias: any, path?: string, deep?: boolean): Promise<any>
  ssh_mkdir(alias: any, parent: any, name: any): Promise<any>
  /** 移到 dest 里。返回 {ok, count, pairs, dirs: {目录: 现在的内容}, error?}，移了一半出错也带着 pairs 和 dirs。 */
  ssh_move(alias: any, paths: any, dest: any): Promise<any>
  ssh_mv_paths(alias: any, pairs: any): Promise<any>
  /** 编辑主机时显示已保存的密码（明文保存，用户要求能反复看到）。 */
  ssh_password(alias: any): Promise<any>
  /** 编辑器代码分析：补全、跳转、找引用。 */
  ssh_py_ask(alias: any, sid: any, method: any, params: any): Promise<any>
  /** 编辑器代码分析：确保服务器上的分析在跑（没装组件返回 ok=False）。 */
  ssh_py_open(alias: any, path: any, folder?: string): Promise<any>
  /** 编辑器代码跳转用：远端 python 的 sys.path。 */
  ssh_py_paths(alias: any): Promise<any>
  /** 编辑器代码分析：按顺序送去打开 / 改动 / 关闭文件。 */
  ssh_py_sync(alias: any, sid: any, msgs: any): Promise<any>
  ssh_read_bytes(alias: any, path: any, limit?: any): Promise<any>
  /** 编辑器打开远程文本文件：返回 text / encoding（utf-8、utf-8-sig、gb18030…）。 */
  ssh_read_file(alias: any, path: any): Promise<any>
  /** 浏览器不认的图片（tif、tga、ppm…）：读回来转成 PNG 再给界面。 */
  ssh_read_image(alias: any, path: any, limit?: any): Promise<any>
  ssh_rename(alias: any, parent: any, old: any, new_: any): Promise<any>
  ssh_restore(alias: any, pairs: any): Promise<any>
  ssh_rm(alias: any, parent: any, names: any): Promise<any>
  ssh_rm_paths(alias: any, paths: any): Promise<any>
  ssh_rmdir(alias: any, path: any): Promise<any>
  /** 编辑器里点「运行」：用选中的环境跑这个 Python 脚本该敲的命令。只返回命令，由界面送进内置终端。 */
  ssh_run_line(alias: any, path: any): Promise<any>
  ssh_save(h: any, old_alias?: any): Promise<any>
  ssh_search_files(alias: any, root: any): Promise<any>
  ssh_search_text(alias: any, root: any, pattern: any, regex?: boolean, case_?: boolean, word?: boolean, includes?: any, excludes?: any): Promise<any>
  /** 终端和运行脚本用哪个环境（只记在本机，不改服务器）。 */
  ssh_set_env(alias: any, env: any): Promise<any>
  /** 置顶或取消置顶主机，并同步到同账号其他设备。 */
  ssh_set_pinned(alias: any, pinned?: boolean): Promise<any>
  /** 设置或清空主机的显示备注，并同步到同账号其他设备。 */
  ssh_set_remark(alias: any, remark?: string): Promise<any>
  /** 把选中的主机（地址、密码、跳板）发给目标用户名或码境设备 ID，对方不用确认，直接出现在他的主机列表里。 */
  ssh_share_send(aliases: any, target: any): Promise<any>
  /** 主机的系统、CPU、内存、系统盘（型号和占用）。界面点开主机或点刷新时调用一次，不定时。 */
  ssh_sysinfo(alias: any): Promise<any>
  /** 看训练日志：第一次读末尾一段，之后带上 offset 只取新增的。只读。 */
  ssh_tail(alias: any, path: any, offset?: any): Promise<any>
  /** 测试一组参数（可以是还没保存的）。已保存的主机编辑时不改密码，就用保存的那个。 */
  ssh_test(h: any): Promise<any>
  ssh_trash(alias: any, parent: any, names: any): Promise<any>
  ssh_upload(alias: any, paths: any, remote_dir: any): Promise<any>
  /** 盯着这些文件夹和文件（隔 20 秒报一次到，不报就停）。有变化推 fs:sub / fs:chg {alias, files: [[路径, mtime, 大小]], gone}。 */
  ssh_watch(alias: any, dirs?: any, files?: any): Promise<any>
  /** 编辑器保存。base_rev = 打开时的版本号（对不上返回 conflict）；"new" = 新建，已有同名文件就拒绝；不给 = 直接覆盖。 */
  ssh_write_file(alias: any, path: any, text: any, encoding?: string, base_rev?: any): Promise<any>
  /** 把输出文件从窗口里用鼠标拖出去（拖到资源管理器、桌面、聊天窗口都行）：在窗口线程上发起系统拖放，只允许复制。前端在鼠标按下并移动后调用。 */
  start_drag(paths: any): Promise<any>
  term_close(tid: any): Promise<any>
  /** 换了环境，已经开着的终端也跟着换；只动停在提示符上的，返回换了哪些。 */
  term_follow_env(alias: any, sure: any, ask: any): Promise<any>
  term_input(tid: any, data: any): Promise<any>
  term_open(alias: any, cols: any, rows: any): Promise<any>
  term_resize(tid: any, cols: any, rows: any): Promise<any>
  uninstall_run(opts: any): Promise<any>
  update_check(): Promise<any>
  /** 用户点击更新弹窗中的「立即更新」后开始下载并重启应用。 */
  update_install(): Promise<any>
  /** 网页告诉我们顶栏空白处（导航和版本号之间）在客户区里的位置（物理像素 [左,上,右,下]）。这一块从网页控件上挖掉，命中测试返回 HTCAPTION。 */
  win_blank(rect: any): Promise<any>
  /** 新布局：客户区铺满窗口、顶部功能栏当标题栏。Win11 保留系统标题栏样式以支持贴靠布局浮层； */
  win_borderless(on: any): Promise<any>
  /** min / max / restore / toggle / close。用系统自带的最大化/还原（有 Windows 的放大动画），范围由钩子里的 WM_GETMINMAXINFO 限制在工作区。 */
  win_cmd(cmd: any): Promise<any>
  /** 网页弹出对话框（遮罩打开）时，顶栏里不是网页画的那一块（原生区域）和右上角按钮也压暗，不然会是一块亮的、对不上的颜色。 */
  win_dim(on: any): Promise<any>
  /** 按住顶部栏空白处拖动窗口：后端直接读鼠标的物理坐标，不受 150% 这类缩放影响，也不用网页一直发消息。松开左键就结束。 */
  win_drag(): Promise<any>
  /** 把窗口叫到最前面（从托盘叫回来、收到授权弹窗、或第二次启动时用）：最小化着就还原。 */
  win_front(): Promise<any>
  /** 现在是不是全屏（F11 / 远程桌面全屏共用同一个状态）。 */
  win_fs(): Promise<any>
  /** 远程桌面全屏切换：盖住整块显示器（含任务栏与标题栏），退出时精准还原窗口位置/最大化状态与自定义标题栏挖孔。 */
  win_fullscreen(on: any): Promise<any>
  /** macOS 26+：在 WKWebView 正下方、NSVisualEffectView 正上方精准定位原生 AppKit.NSGlassEffectView 液态玻璃胶囊。 */
  win_glass_rects(rects: any): Promise<any>
  /** 打开 WebView2 的“非客户区区域”支持：网页里 CSS 标成 app-region: drag 的地方交给系统当标题栏。 */
  win_native_drag(): Promise<any>
  /** 开屏动画盖着页面的程度：True / 1 = 完全盖着，False / 0 = 已撤掉，中间的数 = 淡出过程中的不透明度。原生顶栏那几块（空白拖动区、右上角三个按钮）按它在开屏底色和顶栏底色之间取色。 */
  win_splash(on: any): Promise<any>
  win_zoomed(): Promise<any>
}
