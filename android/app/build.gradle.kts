@file:Suppress("UnstableApiUsage")

import org.gradle.api.file.ConfigurableFileCollection
import org.gradle.api.file.DirectoryProperty
import org.gradle.api.tasks.Classpath
import org.gradle.api.tasks.OutputDirectory
import org.gradle.process.ExecOperations
import javax.inject.Inject

plugins {
    alias(libs.plugins.agp.app)
    alias(libs.plugins.compose.compiler)
    alias(libs.plugins.kotlin.serialization)
    id("kotlin-parcelize")
}

val androidCompileSdkVersion = rootProject.extra["androidCompileSdkVersion"] as Int
val androidCompileSdkVersionMinor = rootProject.extra["androidCompileSdkVersionMinor"] as Int
val androidBuildToolsVersion = rootProject.extra["androidBuildToolsVersion"] as String
val androidMinSdkVersion = rootProject.extra["androidMinSdkVersion"] as Int
val androidTargetSdkVersion = rootProject.extra["androidTargetSdkVersion"] as Int
val androidSourceCompatibility = rootProject.extra["androidSourceCompatibility"] as JavaVersion
val androidTargetCompatibility = rootProject.extra["androidTargetCompatibility"] as JavaVersion
val appVersionCode = rootProject.extra["appVersionCode"] as Int
val appVersionName = rootProject.extra["appVersionName"] as String

val hasRustDeskAar = rootProject.file("rustdesk-repo/cn/zuicat/majing/rustdesk/flutter_release/1.0/flutter_release-1.0.aar").exists()

abstract class GenerateRustDeskProto : DefaultTask() {
    @get:InputDirectory
    @get:PathSensitive(PathSensitivity.RELATIVE)
    abstract val protoDirectory: DirectoryProperty

    @get:Classpath
    abstract val protoc: ConfigurableFileCollection

    @get:OutputDirectory
    abstract val generatedSources: DirectoryProperty

    @get:Inject
    abstract val execOperations: ExecOperations

    @TaskAction
    fun generate() {
        val source = protoDirectory.get().asFile
        val output = generatedSources.get().asFile.apply { mkdirs() }
        val compiler = protoc.singleFile.apply { setExecutable(true) }
        execOperations.exec {
            commandLine(compiler, "--proto_path=$source", "--java_out=lite:$output", File(source, "message.proto"))
        }
    }
}

if (hasRustDeskAar) {
    val protocVersion = "3.25.8"
    val os = System.getProperty("os.name").lowercase()
    val arch = System.getProperty("os.arch").lowercase()
    val classifier = when {
        os.startsWith("windows") -> "windows-x86_64"
        os.startsWith("mac") -> if (arch == "aarch64") "osx-aarch_64" else "osx-x86_64"
        else -> if (arch == "aarch64") "linux-aarch_64" else "linux-x86_64"
    }
    val compiler = configurations.detachedConfiguration(
        dependencies.create("com.google.protobuf:protoc:$protocVersion:$classifier@exe")
    )
    val generateRustDeskProto = tasks.register<GenerateRustDeskProto>("generateRustDeskProto") {
        protoDirectory.set(layout.projectDirectory.dir("src/rustdesk/proto"))
        protoc.from(compiler)
        generatedSources.set(layout.buildDirectory.dir("generated/rustdesk/java"))
    }
    androidComponents.onVariants { variant ->
        variant.sources.java?.addGeneratedSourceDirectory(generateRustDeskProto, GenerateRustDeskProto::generatedSources)
    }
}

android {
    namespace = "cn.zuicat.majing"
    compileSdk = androidCompileSdkVersion
    compileSdkMinor = androidCompileSdkVersionMinor
    buildToolsVersion = androidBuildToolsVersion

    defaultConfig {
        applicationId = "cn.zuicat.majing"
        minSdk = androidMinSdkVersion
        targetSdk = androidTargetSdkVersion
        versionCode = appVersionCode
        versionName = appVersionName
        buildConfigField("boolean", "RUSTDESK_EMBEDDED", hasRustDeskAar.toString())
        manifestPlaceholders["rustdeskEnabled"] = hasRustDeskAar.toString()

        ndk {
            abiFilters += listOf("arm64-v8a")
        }
    }

    buildTypes {
        debug {
            isMinifyEnabled = false
        }
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
        }
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    sourceSets {
        getByName("main") {
            if (hasRustDeskAar) {
                kotlin.directories.add("src/rustdesk/java")
            }
        }
    }

    compileOptions {
        isCoreLibraryDesugaringEnabled = true
        sourceCompatibility = androidSourceCompatibility
        targetCompatibility = androidTargetCompatibility
    }

    packaging {
        resources {
            excludes += setOf(
                "/META-INF/{AL2.0,LGPL2.1}",
                "/META-INF/versions/9/OSGI-INF/MANIFEST.MF",
                "META-INF/DEPENDENCIES",
                "META-INF/LICENSE*",
                "META-INF/NOTICE*",
                "META-INF/BCKEY.DSA",
                "META-INF/BCKEY.SF",
            )
        }
        jniLibs {
            pickFirsts += setOf(
                "lib/arm64-v8a/libc++_shared.so",
                "lib/arm64-v8a/libflutter.so",
                "lib/arm64-v8a/libapp.so",
                "lib/arm64-v8a/librustdesk.so",
            )
        }
    }
}

dependencies {
    coreLibraryDesugaring(libs.desugar.jdk.libs)

    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.core.splashscreen)
    implementation(libs.androidx.browser)
    implementation(libs.androidx.media)
    implementation(libs.androidx.work)

    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.compose.material.icons.extended)
    implementation(libs.androidx.compose.material3)
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.ui.tooling.preview)
    debugImplementation(libs.androidx.compose.ui.tooling)

    implementation(libs.androidx.lifecycle.runtime.ktx)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.lifecycle.viewmodel.compose)
    implementation(libs.androidx.navigationevent.compose)
    implementation(libs.androidx.webkit)

    implementation(libs.kotlinx.coroutines.core)
    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.kotlinx.serialization.json)

    implementation(libs.miuix.ui)
    implementation(libs.miuix.icons.symbol)
    implementation(libs.miuix.nav)
    implementation(libs.miuix.preference)
    implementation(libs.miuix.blur)
    implementation(libs.miuix.glass)

    implementation(platform(libs.okhttp.bom))
    implementation(libs.okhttp)
    implementation(libs.hiddenapibypass)
    implementation(libs.material.color.utilities)

    implementation(libs.jsch)
    implementation(libs.bcprov)

    implementation(libs.coil.compose)
    implementation(libs.coil.okhttp)

    if (hasRustDeskAar) {
        implementation("cn.zuicat.majing.rustdesk:flutter_release:1.0")
        implementation(libs.xxpermissions)
        implementation("com.google.protobuf:protobuf-javalite:3.25.8")
        val verifierAar = file("libs/rustls-platform-verifier-0.1.1.aar")
        if (verifierAar.exists()) {
            implementation(files(verifierAar))
        }
    }

    testImplementation(libs.junit)
    testImplementation("org.json:json:20240303")
}
