# RustDesk native JNI & Flutter bridge
-keep class ffi.** { *; }
-keep class com.carriez.flutter_hbb.** { *; }
-keep class org.rustls.platformverifier.** { *; }
-keep class cn.zuicat.majing.ui.remote.RemoteDesktopActivity { *; }
# Flutter's embedding resolves this generated registrant by class and method name.
-keep class io.flutter.plugins.GeneratedPluginRegistrant {
    public static void registerWith(io.flutter.embedding.engine.FlutterEngine);
}
-keepclassmembers class cn.zuicat.majing.MajingApplication {
    public java.lang.String rustDocumentStorage(java.lang.String);
}

# JSch & BouncyCastle
-dontwarn org.bouncycastle.**
-dontwarn com.jcraft.jsch.**
# JSch loads SSH algorithms and providers by class name from its configuration.
-keep class com.jcraft.jsch.** { *; }
-keep class org.bouncycastle.jcajce.provider.** { *; }
