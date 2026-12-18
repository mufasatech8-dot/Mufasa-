# MUFASA 1.7.0 — Android standalone integration (work in progress)

Is build mein Python signal engine ko Chaquopy ke zariye Android app ke andar bundle kiya gaya hai. Android app launch par foreground service start karta hai; service Python API ko sirf `127.0.0.1:8765` par start karti hai. Dashboard isi local API se connect hota hai. Signals, cache aur paper-trading databases Android app ke private files directory mein save honge.

## Important limitations / validation

- Yeh integration source-level par add ki gayi hai; is environment mein Android SDK/Gradle build available nahi, is liye APK compile ya device par runtime verify nahi hua.
- Android foreground-service restrictions, manufacturer battery controls, notification permission aur Android version ke mutabiq background lifetime badal sakti hai. Android OS force-stop kare to scanning ruk sakti hai.
- Internet Binance public market data ke liye zaroori hai. Mac ya paid server runtime ke liye required nahi hona chahiye after successful APK build.
- Existing strategy/configuration ko jaan-boojh kar alter nahi kiya. Auto mode config paper mode mein hi hai; live execution enable nahi ki.
- App ka web dashboard `http://127.0.0.1:8765` local engine se connect hota hai. Browser-on-Mac hosting is separate and remains available using existing scripts.

## Build

Android Studio with Android SDK + JDK 17 or compatible JDK, then:

```bash
cd app
npm ci
npm run sync
cd android
./gradlew assembleDebug
```

Expected output: `app/android/app/build/outputs/apk/debug/app-debug.apk`.

Device test required before daily use: app launch, `/health`, one manual scan, local database persistence, screen-off behaviour, notification permission, battery optimization, reboot/force-stop behaviour, and no unexpected network/API dependency to Mac.
