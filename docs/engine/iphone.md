# The iPhone and iPad app

The app shows your map without a signal, records hikes with GPS, saves photo waypoints, and syncs with your hosted map. There's no
App Store version: you build it on a Mac and put it on your own devices.

## What you need

- A Mac with a current version of Xcode. The app is developed with Xcode 27.2.
- An iPhone or iPad with iOS 18 or later, a cable, and
  [Developer Mode](https://developer.apple.com/documentation/xcode/enabling-developer-mode-on-a-device) turned on.
- A [paid Apple Developer membership](https://developer.apple.com/support/compare-memberships/). A free account can work for trying
  it, but its apps stop opening after 7 days.
- [Your hosted map](hosting.md), deployed, with `check_host` set. The app downloads your map from it. Until someone signs in, the app
  shows only a made-up sample.

Work in the same private copy of the repository as your hosted map.

## 1. Set your identifiers

Add this to `property.toml`:

```toml
[ios]
team_id = "<your team ID>"
bundle_id = "com.example.mywoods"
app_name = "My Woods"
url_scheme = "mywoods"
```

- `team_id` is at [developer.apple.com/account](https://developer.apple.com/account), under Membership details.
- `bundle_id` is any reverse-domain name that no other app uses.
- `url_scheme` is a short lowercase word. Set it before you deploy the hosted map, or deploy again after changing it: the website uses it
  to send people back to the app.
- **`data_folder` can never change once a phone has data,** because hikes are stored under it. The default, `Silva`, is fine.

## 2. Write the Xcode project

```sh
.venv/bin/python scripts/generate_ios_project.py
```

Run it again after any change to `[ios]`, `[deploy]` or `[brand]`. The project's folders and targets are always called Silva; your
own names go on the app itself.

## 3. Install it

Sign in to Xcode with your Apple account, under Settings, Accounts. Connect the phone, unlock it, then:

```sh
scripts/phone.sh
```

It builds the development app, installs it and opens it. If the phone doesn't trust you yet or Developer Mode is off, it says what to tap.
This app has `Dev` after its name and keeps its own data, apart from a release build.

You can also open `ios/Silva.xcodeproj` in Xcode and press Run.

## 4. Connect it

Allow location **While Using the App**, with **Precise Location** on. Enter an email address you've
[added to the hosted map](hosting.md#add-people), and sign in. The app downloads your map and works offline from then on.

## Share it with family

Other people can use the app through TestFlight, Apple's testing service: archive the Silva scheme in Xcode, upload it to App Store Connect
and add them as internal testers. `scripts/testflight.sh` automates this for the maintainer's own setup, and its tests expect tools that
aren't in this repository, so use Xcode instead.

**Don't delete the app from a phone that has hikes you haven't synced.** Deleting it erases them.
