document.querySelectorAll("[data-confirm]").forEach((button) => {
    button.addEventListener("click", (event) => {
        const message = button.dataset.confirm;

        if (message && !window.confirm(message)) {
            event.preventDefault();
        }
    });
});

const placeInput = document.querySelector("#place-input");
const categorySelect = document.querySelector("#category-select");

function suggestCategory(place) {
    const rules = window.AUTO_CATEGORY_RULES || {};
    const text = place.toLowerCase();

    for (const [category, keywords] of Object.entries(rules)) {
        if (keywords.some((keyword) => text.includes(keyword.toLowerCase()))) {
            return category;
        }
    }

    return "";
}

if (placeInput && categorySelect) {
    placeInput.addEventListener("input", () => {
        const suggested = suggestCategory(placeInput.value);

        if (suggested && !categorySelect.dataset.userChanged) {
            categorySelect.value = suggested;
        }
    });

    categorySelect.addEventListener("change", () => {
        categorySelect.dataset.userChanged = "true";
    });
}

const uploadInput = document.querySelector("#upload-file-input");
const pasteDropZone = document.querySelector("#paste-drop-zone");
const selectedFileName = document.querySelector("#selected-file-name");
const quickPasteText = document.querySelector("#quick-paste-text");

function setUploadFile(file) {
    if (!uploadInput || !file) return;

    const dataTransfer = new DataTransfer();
    dataTransfer.items.add(file);
    uploadInput.files = dataTransfer.files;

    if (selectedFileName) {
        selectedFileName.textContent = `선택됨: ${file.name}`;
    }

    if (pasteDropZone) {
        pasteDropZone.classList.add("has-file");
    }
}

if (uploadInput && selectedFileName) {
    uploadInput.addEventListener("change", () => {
        const file = uploadInput.files[0];
        selectedFileName.textContent = file ? `선택됨: ${file.name}` : "아직 선택된 파일이 없습니다.";
        pasteDropZone?.classList.toggle("has-file", Boolean(file));
    });
}

if (pasteDropZone && uploadInput) {
    pasteDropZone.addEventListener("click", () => {
        pasteDropZone.focus();
    });

    function handleClipboardPaste(event) {
        const items = event.clipboardData?.items || [];
        for (const item of items) {
            if (item.type.startsWith("image/")) {
                const blob = item.getAsFile();
                const extension = item.type.split("/")[1] || "png";
                const file = new File([blob], `pasted-card-history.${extension}`, {
                    type: item.type,
                });
                setUploadFile(file);
                event.preventDefault();
                return;
            }
        }

        const text = event.clipboardData?.getData("text/plain") || "";
        if (text.trim() && quickPasteText) {
            quickPasteText.value = quickPasteText.value
                ? `${quickPasteText.value.trim()}\n\n${text.trim()}`
                : text.trim();
            quickPasteText.focus();
            event.preventDefault();
        }
    }

    pasteDropZone.addEventListener("paste", handleClipboardPaste);

    document.addEventListener("paste", (event) => {
        if (document.activeElement && ["INPUT", "TEXTAREA"].includes(document.activeElement.tagName)) {
            return;
        }
        handleClipboardPaste(event);
    });

    pasteDropZone.addEventListener("dragover", (event) => {
        event.preventDefault();
        pasteDropZone.classList.add("is-dragging");
    });

    pasteDropZone.addEventListener("dragleave", () => {
        pasteDropZone.classList.remove("is-dragging");
    });

    pasteDropZone.addEventListener("drop", (event) => {
        event.preventDefault();
        pasteDropZone.classList.remove("is-dragging");

        const file = event.dataTransfer?.files?.[0];
        if (file) {
            setUploadFile(file);
        }
    });
}

const calendarDays = document.querySelectorAll("[data-calendar-day]");
const calendarDetails = document.querySelectorAll("[data-calendar-detail]");

calendarDays.forEach((dayButton) => {
    dayButton.addEventListener("click", () => {
        if (dayButton.classList.contains("is-muted")) return;

        const selectedDay = dayButton.dataset.calendarDay;
        calendarDays.forEach((button) => {
            button.classList.toggle("is-selected", button.dataset.calendarDay === selectedDay);
        });
        calendarDetails.forEach((detail) => {
            detail.classList.toggle("is-hidden", detail.dataset.calendarDetail !== selectedDay);
        });
    });
});
