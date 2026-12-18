# MUFASA Signals 1.7.0 — Android Standalone

## Is update mein kya hai
- Python signal engine Chaquopy ke zariye Android APK ke andar bundle hota hai.
- App launch par Android foreground service local Python API ko `127.0.0.1:8765` par start karti hai.
- Android dashboard apne phone ke local engine se connect hota hai; Mac/server address ki zaroorat nahi.
- Signals, cache aur paper databases Android app ke private storage mein rehte hain.
- Binance public market data ke liye internet chahiye.
- Existing strategy/configuration preserve ki gayi; live trading enable nahi ki.

## APK build
Requirements: Android Studio + Android SDK, JDK compatible with AGP 8.13 (JDK 17+ recommended), Node.js 20+.

1. ZIP extract karein.
2. `BUILD_ANDROID.command` run karein, ya terminal mein:

```bash
cd app
npm ci
npm run sync
cd android
./gradlew assembleDebug
```

APK output: `app/android/app/build/outputs/apk/debug/app-debug.apk` aur build script isay `dist/MufasaSignals-v1.7.0-standalone-debug.apk` mein copy karta hai.

## Important
- Is environment mein Android SDK/Gradle toolchain nahi hai, is liye APK yahan compile ya physical phone par test nahi hua.
- Android manufacturer battery optimization, notification permission aur OS background restrictions scanner ko rok sakti hain. App notification mein MUFASA service running status dikhayegi; force-stop karne par scanner ruk jayega.
- Internet Binance market data ke liye required hai. Mac ya paid server normal APK operation ke liye required nahi hona chahiye.
- Android foreground service ko OS kabhi bhi battery/thermal/policy reasons se stop kar sakta hai; 24/7 uninterrupted operation ki guarantee nahi.
- Pehli device test mein app open karein, notifications allow karein, dashboard health/scan test karein, phir screen off karke service behaviour verify karein.
- APK debug-signed hoga. Production release signing ke liye apni private signing key ko secure rakhein; signing credentials is source bundle mein include nahi kiye gaye.
