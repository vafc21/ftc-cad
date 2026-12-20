# Ideas that need more app support

The implemented screens use existing data and actions. These optional features are absent
from the UI and would need additional work.

- **View cube.** Show the current orientation and let students choose a face or an
  isometric view. The viewer would need to report camera orientation and accept a
  direction while preserving the target and zoom.
- **Part selection.** Highlight a part in the model when its row is selected and select
  the corresponding row when the part is picked in 3D. The viewer would need a stable
  mapping between report entries and rendered geometry. The current list is read-only.
- **Version timeline.** Show saved versions and let a teammate preview one. This needs
  a history query and a preview state that keeps drafts and unaccepted changes intact.
