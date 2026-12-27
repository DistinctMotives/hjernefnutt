# Reaching it from outside

> **Don't expose hjernefnutt directly to the internet.** It has a login and API keys, but it's a personal tool, not
> hardened for public exposure: put something in front of it that authenticates first, and keep port 8765 off your
> router's port forwards.

Two setups that work well:

## Tailscale (private network, simplest)

Only your own devices can reach it. Install Tailscale on the host and on
the devices that need access, publish the port on the host only (`"127.0.0.1:8765:8765"` in `compose.yml`), then:

```sh
tailscale serve --bg 8765        # https://<host>.<tailnet>.ts.net, valid certificate, tailnet only
```

Agents on machines in your tailnet use `https://<host>.<tailnet>.ts.net/mcp`. Agents running in the cloud can't reach
it this way.

## Pangolin (public URL behind single sign-on)

A self-hosted tunnel with SSO, useful when you want a normal URL on your
own domain:

1. Add a resource for hjernefnutt: method HTTP, target `<container or host>:8765`, with SSO on for the whole resource.
2. For each agent, create a share link (access token) for that resource. Agents send it as two extra headers, next to
   their hjernefnutt key:

   ```sh
   claude mcp add --transport http -s user hjernefnutt https://brain.example.com/mcp \
     --header "P-Access-Token-Id: <token id>" \
     --header "P-Access-Token: <token>" \
     --header "Authorization: Bearer <hjernefnutt key>"
   ```

   An agent then needs both a valid Pangolin token and a hjernefnutt key; you log in through SSO as usual. (Check the
   share-link dialog in your Pangolin version for the exact header names.)
3. If installing the app on your phone doesn't offer an icon, add an "Always allow" rule for `/pwa/*`: it only holds
   the app name and icons.

## Other reverse proxies

Caddy, Traefik, nginx and others work too: pass `X-Forwarded-Proto` so login cookies are marked secure,
and don't use the `Authorization` header for the proxy's own authentication, because hjernefnutt needs it for API keys.
If the proxy runs in another container or on another machine, set `FORWARDED_ALLOW_IPS` to its address. Otherwise all
visitors share one login lockout, and the log shows the proxy's address.

## On your phone

The web UI has a mobile layout and can be installed as an app: in Chrome on Android, open the menu and choose **Install
app** (or **Add to home screen**). It opens in its own window without the browser bar.

- **Share to hjernefnutt:** once installed, it shows up in Android's Share menu. Sharing a link or text opens a filled-in
  note for `inbox/`; you pick the vault and nothing is saved until you press Save.
- **Offline reading:** notes you have opened stay readable when the server can't be reached (read-only until it's back).
  This needs HTTPS. Logging out clears the copies kept on the phone.
