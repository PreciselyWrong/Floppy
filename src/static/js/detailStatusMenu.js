// One-tap status control on the detail page. It sends the same requests as the
// media card's quick status (a state read, then PATCH or POST on the same
// endpoints), then keeps the track button labels in step without a reload.
// The request is duplicated from frontend/ui/mediaCardQuickStatus.web.js because
// this page script is not bundled; change both together.

async function saveDetailStatus(props, status, csrfToken) {
  const { mediaType, source, mediaId, seasonNumber, instanceId } = props.identity;
  const segment = (value) => encodeURIComponent(value);
  const coordinated = mediaType === "season";
  const base =
    `${props.basePath}/api/v1/media/${segment(coordinated ? "tv" : mediaType)}/${segment(source)}/${segment(mediaId)}` +
    (coordinated ? `/${segment(seasonNumber)}` : "");
  const stateResponse = await fetch(`${base}/state/`, {
    credentials: "same-origin",
    headers: { Accept: "application/json" },
  });
  if (!stateResponse.ok) throw new Error("state");
  const state = await stateResponse.json();
  const tracked = Boolean(state.tracked);
  if (!tracked && source === "manual") throw new Error("manual");
  const path = tracked
    ? `${base}/${instanceId != null ? `history/${segment(instanceId)}/` : ""}`
    : `${props.basePath}/api/v1/media/${segment(mediaType)}/`;
  const body = tracked
    ? { status }
    : { source, media_id: mediaId, ...(coordinated ? { season_number: seasonNumber } : {}), status };
  const response = await fetch(path, {
    method: tracked ? "PATCH" : "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken || "" },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw new Error("save");
}

document.addEventListener("alpine:init", () => {
  Alpine.data("detailStatusMenu", (menuId) => {
    const props = JSON.parse(document.getElementById(menuId).textContent);
    return {
      props,
      // $el inside a method is the element that fired the handler, so the
      // component root is kept from init, where $el is the root.
      root: null,
      init() {
        this.root = this.$el;
      },
      status: props.status,
      label: props.currentLabel,
      options: props.options,
      open: false,
      busy: false,
      error: "",
      csrfToken() {
        return this.root.querySelector('input[name="csrfmiddlewaretoken"]')?.value || "";
      },
      items() {
        return [...(this.$refs.menu?.querySelectorAll('[role="menuitem"]') || [])];
      },
      openMenu() {
        this.open = true;
        this.$nextTick(() => this.items()[0]?.focus());
      },
      toggle() {
        if (this.open) this.close();
        else this.openMenu();
      },
      close() {
        if (!this.open) return;
        this.open = false;
        this.$refs.trigger?.focus();
      },
      move(step) {
        const items = this.items();
        if (!items.length) return;
        const index = items.indexOf(document.activeElement);
        items[(index + step + items.length) % items.length].focus();
      },
      refreshTrackButtons() {
        const root = this.root.closest("[data-track-action-root]");
        if (!root) return;
        root.querySelectorAll("[data-track-status-label]").forEach((node) => {
          node.textContent = this.label;
        });
        // A split root refreshes itself from the server through this trigger,
        // which also re-renders its labels and this control.
        if (root.hasAttribute("hx-trigger") && window.htmx) window.htmx.trigger(root, "checkin-refresh");
      },
      async choose(value) {
        this.open = false;
        this.busy = true;
        this.error = "";
        try {
          await saveDetailStatus(this.props, value, this.csrfToken());
          this.status = value;
          this.label = this.options.find((option) => option.value === value).label;
          this.refreshTrackButtons();
          document.dispatchEvent(
            new CustomEvent("showToast", {
              detail: {
                message: this.props.changedMessage.replace("%(status)s", this.label),
                type: "success",
              },
            }),
          );
        } catch {
          this.error = this.props.errorMessage;
        } finally {
          this.busy = false;
        }
      },
    };
  });
});
