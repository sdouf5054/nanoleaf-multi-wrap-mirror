"""USB connection of the settings pages that light the LEDs themselves.

A page derives from DeviceOwnerMixin, sets _DEVICE_OWNER, has a signal request_mirror_stop and calls
_init_device_owner(device_manager) before it uses:
    owns_device: whether the page may light LEDs now
    _toggle_connection(), _device_cleanup()
    _show_connection(connected), _on_device_force_released(): overridden by the page
"""

from ui.dialogs import msg_warning


class DeviceOwnerMixin:
    _DEVICE_OWNER = ""

    def _init_device_owner(self, device_manager):
        self.dm = device_manager
        if self.dm:
            self.dm.force_released.connect(self._on_force_released)

    @property
    def owns_device(self):
        return bool(self.dm and self.dm.is_connected and self.dm.owner == self._DEVICE_OWNER)

    def _show_connection(self, connected):
        raise NotImplementedError

    def _on_device_force_released(self):
        pass

    def _on_force_released(self, prev_owner):
        if prev_owner == self._DEVICE_OWNER:
            self._on_device_force_released()
            self._show_connection(False)

    def _toggle_connection(self):
        if not self.dm:
            return
        if self.owns_device:
            self._on_device_force_released()
            self.dm.release(self._DEVICE_OWNER)
            self._show_connection(False)
            return
        self.request_mirror_stop.emit()
        try:
            self.dm.acquire(self._DEVICE_OWNER)
        except Exception as e:
            msg_warning(self, "연결 실패", str(e))
        else:
            self._show_connection(True)

    def _device_cleanup(self):
        if self.dm:
            self.dm.release(self._DEVICE_OWNER)
