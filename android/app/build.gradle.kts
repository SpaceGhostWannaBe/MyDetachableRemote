plugins {
    id("com.android.application")
    id("com.chaquo.python")
}

// The Python server is the same tvcommander package the PC version runs, copied in from the repo root.
val syncPython by tasks.registering(Sync::class) {
    from(rootProject.file("../tvcommander")) {
        into("tvcommander")
        exclude("**/__pycache__/**", "**/*.pyc")
    }
    into(layout.buildDirectory.dir("tvc-python"))
}
tasks.named("preBuild") { dependsOn(syncPython) }
// Chaquopy's merge<Variant>PythonSources reads the copy.
tasks.matching { it.name.startsWith("merge") && it.name.endsWith("PythonSources") }
    .configureEach { dependsOn(syncPython) }

// Release signing comes from environment variables (GitHub Actions secrets); without them the
// release build is signed with the debug key, which is fine for trying it but not for sharing updates.
val keystore = System.getenv("TVC_KEYSTORE")?.let { file(it) }?.takeIf { it.exists() }

android {
    namespace = "io.github.tvcommander"
    compileSdk = 36

    defaultConfig {
        applicationId = "io.github.tvcommander"
        minSdk = 26
        targetSdk = 36
        versionCode = (findProperty("versionCode") as String?)?.toInt() ?: 1
        versionName = (findProperty("versionName") as String?) ?: "1.0.0"
        ndk {
            // Phones are arm64; x86_64 is for the emulator.
            abiFilters += listOf("arm64-v8a", "x86_64")
        }
    }

    signingConfigs {
        if (keystore != null) {
            create("release") {
                storeFile = keystore
                storePassword = System.getenv("TVC_KEYSTORE_PASSWORD")
                keyAlias = System.getenv("TVC_KEY_ALIAS")
                keyPassword = System.getenv("TVC_KEY_PASSWORD")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.findByName("release") ?: signingConfigs.getByName("debug")
        }
    }

    buildFeatures {
        buildConfig = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

chaquopy {
    defaultConfig {
        version = "3.13"
        pip {
            // zeroconf ships no pure-Python wheel any more, and adb-shell only a source package that
            // Chaquopy won't build: wheels/ holds pure wheels built from their source
            // (see ../tools/pure_wheel.py). Everything else comes from PyPI or Chaquopy's own index.
            options("--find-links", file("wheels").absolutePath)
            install("-r", "requirements.txt")
        }
    }
    sourceSets {
        getByName("main") {
            srcDir(layout.buildDirectory.dir("tvc-python"))
        }
    }
}
