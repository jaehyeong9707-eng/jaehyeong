const chartData = window.CHART_DATA || {};

const chartColors = [
    "#2563eb",
    "#16a34a",
    "#f59e0b",
    "#dc2626",
    "#7c3aed",
    "#0891b2",
    "#4b5563",
    "#db2777",
    "#65a30d",
    "#ea580c",
];

function hasValues(values) {
    return Array.isArray(values) && values.some((value) => Number(value) > 0);
}

function baseOptions(extraOptions = {}) {
    return {
        responsive: true,
        maintainAspectRatio: false,
        resizeDelay: 150,
        animation: false,
        plugins: {
            legend: {
                position: "bottom",
                labels: {
                    boxWidth: 14,
                    padding: 14,
                },
            },
        },
        ...extraOptions,
    };
}

function renderDoughnutChart(id, labels, values) {
    const canvas = document.getElementById(id);
    if (!canvas || !window.Chart || !hasValues(values)) return;

    new Chart(canvas, {
        type: "doughnut",
        data: {
            labels,
            datasets: [{
                data: values,
                backgroundColor: chartColors,
                borderWidth: 1,
            }],
        },
        options: baseOptions({
            cutout: "58%",
        }),
    });
}

function renderLineChart(id, labels, values) {
    const canvas = document.getElementById(id);
    if (!canvas || !window.Chart || !hasValues(values)) return;

    new Chart(canvas, {
        type: "line",
        data: {
            labels,
            datasets: [{
                label: "월별 지출",
                data: values,
                borderColor: "#2563eb",
                backgroundColor: "rgba(37, 99, 235, 0.12)",
                fill: true,
                tension: 0.25,
                pointRadius: 3,
            }],
        },
        options: baseOptions({
            plugins: {
                legend: { display: false },
            },
            scales: {
                x: {
                    ticks: { maxRotation: 0 },
                },
                y: {
                    beginAtZero: true,
                },
            },
        }),
    });
}

function renderBarChart(id, labels, values, label) {
    const canvas = document.getElementById(id);
    if (!canvas || !window.Chart || !hasValues(values)) return;

    new Chart(canvas, {
        type: "bar",
        data: {
            labels,
            datasets: [{
                label,
                data: values,
                backgroundColor: chartColors,
                borderWidth: 0,
                borderRadius: 6,
            }],
        },
        options: baseOptions({
            indexAxis: "y",
            plugins: {
                legend: { display: false },
            },
            scales: {
                x: {
                    beginAtZero: true,
                },
            },
        }),
    });
}

function renderStackedBarChart(id, labels, datasets) {
    const canvas = document.getElementById(id);
    if (!canvas || !window.Chart || !Array.isArray(datasets) || !datasets.length) return;

    new Chart(canvas, {
        type: "bar",
        data: {
            labels,
            datasets: datasets.map((dataset, index) => ({
                ...dataset,
                backgroundColor: chartColors[index % chartColors.length],
                borderWidth: 0,
                borderRadius: 4,
            })),
        },
        options: baseOptions({
            scales: {
                x: {
                    stacked: true,
                },
                y: {
                    stacked: true,
                    beginAtZero: true,
                },
            },
        }),
    });
}

renderBarChart(
    "monthCategoryChart",
    chartData.monthCategory?.labels || [],
    chartData.monthCategory?.values || [],
    "선택 월 카테고리별 지출"
);

renderStackedBarChart(
    "monthlyCategoryStackChart",
    chartData.monthlyCategoryStack?.labels || [],
    chartData.monthlyCategoryStack?.datasets || []
);

renderDoughnutChart(
    "categoryChart",
    chartData.category?.labels || [],
    chartData.category?.values || []
);

renderLineChart(
    "monthlyChart",
    chartData.monthly?.labels || [],
    chartData.monthly?.values || []
);

renderDoughnutChart(
    "typeChart",
    chartData.type?.labels || [],
    chartData.type?.values || []
);
