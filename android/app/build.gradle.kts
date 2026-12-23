import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

// One version for both apps: read from the desktop package (vidgrab/__init__.py).
val initPy = rootProject.file("../vidgrab/__init__.py").readText()
val appVersion = Regex("""APP_VERSION\s*=\s*"([^"]+)"""").find(initPy)!!.groupValues[1]
val githubRepo = Regex("""GITHUB_REPO\s*=\s*"([^"]+)"""").find(initPy)!!.groupValues[1]
val versionParts = appVersion.split(".").map { it.toIntOrNull() ?: 0 } + listOf(0, 0, 0)

// Release signing: a key kept outside the repo (build-apk.ps1 creates it on first build).
// Every release must use the same key, or Android refuses to install updates over it.
val signingFile = File(System.getenv("LOCALAPPDATA") ?: System.getProperty("user.home"), "VidGrab-build/android-signing.properties")
val signing = Properties().apply { if (signingFile.exists()) signingFile.inputStream().use { load(it) } }

// The engine is the desktop's own Python code, copied in so both apps stay in step.
val pyAssets = layout.buildDirectory.dir("generated/pyassets")
val copyEngine by tasks.registering(Sync::class) {
    into(pyAssets.map { it.dir("py") })
    from("src/main/python")
    from(rootProject.file("../vidgrab")) {
        include("*.py")      // every engine module, so new site helpers come along
        // the desktop window only: its screens and the browser-extension bridge (audiolab.py
        // comes along: the Audio lab tab runs it through vg_server.py)
        exclude("ui.py", "theme.py", "preview.py", "updater.py", "bridge.py",
                "library.py", "install_guide.py", "clipboard.py", "motion.py", "subtitles.py")
        into("vidgrab")
    }
}

android {
    namespace = "app.vidgrab"
    compileSdk = 36

    defaultConfig {
        applicationId = "app.vidgrab"
        minSdk = 24
        targetSdk = 35
        versionName = appVersion
        versionCode = versionParts[0] * 10000 + versionParts[1] * 100 + versionParts[2]
        buildConfigField("String", "GITHUB_REPO", "\"$githubRepo\"")
        // -PemulatorAbi adds x86_64 so the emulator check (widget-check.yml) can run the engine
        ndk { abiFilters += listOf("arm64-v8a", "armeabi-v7a") + if (project.hasProperty("emulatorAbi")) listOf("x86_64") else emptyList() }
    }

    signingConfigs {
        if (signing.getProperty("storeFile") != null) {
            create("release") {
                storeFile = file(signing.getProperty("storeFile"))
                storePassword = signing.getProperty("storePassword")
                keyAlias = signing.getProperty("keyAlias")
                keyPassword = signing.getProperty("keyPassword")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.findByName("release") ?: signingConfigs.getByName("debug")
        }
    }

    sourceSets["main"].assets.srcDir(pyAssets)

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    buildFeatures {
        compose = true
        buildConfig = true
    }
    packaging {
        // python, ffmpeg and QuickJS run as programs from nativeLibraryDir, so they must be extracted
        jniLibs.useLegacyPackaging = true
        resources.excludes += listOf("META-INF/DEPENDENCIES", "META-INF/LICENSE*", "META-INF/NOTICE*")
    }
}

kotlin { compilerOptions { jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17) } }

tasks.named("preBuild") { dependsOn(copyEngine) }

dependencies {
    val ytdl = "0.18.1"
    implementation("io.github.junkfood02.youtubedl-android:library:$ytdl")
    implementation("io.github.junkfood02.youtubedl-android:ffmpeg:$ytdl")

    implementation(platform("androidx.compose:compose-bom:2025.10.01"))
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.foundation:foundation")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended")
    implementation("androidx.activity:activity-compose:1.11.0")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.9.4")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.9.4")
    implementation("androidx.core:core-ktx:1.17.0")
    implementation("androidx.documentfile:documentfile:1.1.0")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.10.2")
    implementation("io.coil-kt:coil-compose:2.7.0")

    val media3 = "1.8.0"
    implementation("androidx.media3:media3-exoplayer:$media3")
    implementation("androidx.media3:media3-exoplayer-hls:$media3")
    implementation("androidx.media3:media3-ui:$media3")
}
