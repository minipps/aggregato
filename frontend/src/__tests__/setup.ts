/** What jsdom leaves out: it knows the dialog element, but not how to open or close one. */

HTMLDialogElement.prototype.showModal = function showModal(this: HTMLDialogElement) { this.open = true }
HTMLDialogElement.prototype.close = function close(this: HTMLDialogElement) { this.open = false }
