# How the release notes for DEFA Balancer read

DEFA Balancer is a Home Assistant integration for the DEFA Balancer, a load management unit for EV charging. The
Balancer broadcasts its current measurements twice a second to multicast group `234.222.250.1` on UDP port `57082`;
the integration receives them without a cloud or an account, finds the Balancer on its own, and gives it sensors for
the current of each phase and the estimated power per phase and in total, updated every 10 seconds. A Balancer on
another network reaches Home Assistant through a relay that forwards its data, as unicast, to UDP port `57082`.

## Who reads them

People who use Home Assistant and have a DEFA Balancer in their EV charging setup. Most know their Balancer and Home
Assistant's UI, not networking. Some run VLANs or relays and want to know exactly what their network has to allow.

- Say first, in plain language, what changes for the user and what they need to do.
- Then add the technical detail an advanced user needs, where the change has one: the address or port that must be
  reachable, what a relay must forward, the sensor it affects. At most one sentence, after the plain one, never
  instead of it.
- Leave out how the integration works inside: its classes, functions, tests and internal terms such as coordinator,
  config entry, listener or socket.

## Length

The notes say what changed, not how to use it — the user documentation covers that.

- One sentence per bullet, plus at most one sentence of technical detail. No setup walkthroughs, field names,
  button labels or lists of what a screen shows, and nothing about when the setup offers a choice.
- One bullet per feature: fold its smaller consequences (reconfigure, diagnostics, repair notices, error handling)
  into that bullet or leave them out.
- A new language gets one bullet under what is new, naming it. A language is new when its file under `translations/`
  is marked `A` (added) in the final changed files. A changed language file is not news: every language the
  integration ships is kept up to date with each change, so leave those out.
- A whole release should fit on a phone screen: usually three to six bullets in total.

## Order

1. Anything a user must do **before or while updating** comes first, as numbered steps, with nothing above it but one
   sentence of context.
2. Other changes that break something a user relies on: say what stops working and what to do instead.
3. What is new, grouped by what the user notices, not by code area.
4. Fixes.

## Rules

- Use Home Assistant's own names for its menus, in bold, with `>` between steps: **Settings** > **Devices & services**.
- "Balancer" for the device, never "load balancer" or "unit". "Relay" for whatever forwards its data from another
  network.
- No internal work: tests, refactoring, tooling, agent review.
