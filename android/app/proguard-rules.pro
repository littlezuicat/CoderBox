# JSch & BouncyCastle
-dontwarn org.bouncycastle.**
-dontwarn com.jcraft.jsch.**
# JSch loads SSH algorithms and providers by class name from its configuration.
-keep class com.jcraft.jsch.** { *; }
-keep class org.bouncycastle.jcajce.provider.** { *; }
