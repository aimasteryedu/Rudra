# RUDRA-AI mobile

Open your RUDRA-AI VPS HTTPS URL on your phone. Sign in with the same hub access key used on your desktop, then install the standalone app from your browser's home screen menu. Cloud work stays on the VPS when you close the app.

## Android and iOS native shell source

The Capacitor app opens your own HTTPS hub in a native window. Configure it with your domain before syncing. The application uses the hub sign-in screen and does not package the access key.

```bash
npm ci
npm run configure -- https://rudra.example.com
npx cap add android
npm run sync
npx cap open android
```

For iOS, on a Mac with Xcode, use `npx cap add ios`, `npm run sync`, and `npx cap open ios`. Use Android Studio or Xcode for device builds and signing. This source is for builds connected to your own hub.
