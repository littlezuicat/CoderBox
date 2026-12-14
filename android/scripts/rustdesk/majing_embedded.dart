import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'common.dart';
import 'mobile/pages/server_page.dart';
import 'models/platform_model.dart';

const _host = MethodChannel('majing_rdesk');

class MajingLaunch {
  MajingLaunch(this.values);

  final Map<String, dynamic> values;

  static Future<MajingLaunch> read() async {
    final values =
        await _host.invokeMapMethod<String, dynamic>('getLaunchConfig');
    return MajingLaunch(values ?? const {});
  }

  String text(String key) => values[key] as String? ?? '';

  bool get sharesScreen => values['hostShareMode'] == true;

  Future<void> applyServer() async {
    final server = text('server');
    if (server.isEmpty) return;
    await bind.mainSetOption(key: 'custom-rendezvous-server', value: server);
    await bind.mainSetOption(key: 'key', value: text('key'));
  }

  static Future<void> close() async {
    await _host.invokeMethod<void>('closeActivity');
  }
}

class MajingRemoteHome extends StatefulWidget {
  const MajingRemoteHome(this.launch, {super.key});

  final MajingLaunch launch;

  @override
  State<MajingRemoteHome> createState() => _MajingRemoteHomeState();
}

class _MajingRemoteHomeState extends State<MajingRemoteHome> {
  bool _startupFailed = false;

  @override
  void initState() {
    super.initState();
    if (!widget.launch.sharesScreen) {
      WidgetsBinding.instance.addPostFrameCallback((_) async {
        if (!mounted) return;
        final launch = widget.launch;
        try {
          if (launch.text('id').isEmpty) throw StateError('Missing remote ID');
          await connect(
            context,
            launch.text('id'),
            password: launch.text('password'),
            forceRelay: launch.values['forceRelay'] == true,
          );
        } catch (_) {
          if (mounted) setState(() => _startupFailed = true);
        }
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final launch = widget.launch;
    final sharePage = launch.sharesScreen ? ServerPage() : null;
    final title = launch.text('title');
    return Scaffold(
      appBar: AppBar(
        leading: BackButton(onPressed: MajingLaunch.close),
        title: Text(title.isEmpty ? '远程桌面' : title),
        actions: sharePage?.appBarActions,
      ),
      body: sharePage ??
          Center(
            child: _startupFailed
                ? const Text('无法打开远程桌面')
                : const CircularProgressIndicator(),
          ),
    );
  }
}
