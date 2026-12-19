# Dashboard Builder

The **Dashboard Builder** is Galadril's visual editor for composing monitoring
views. You can arrange widget previews, configure their presentation and export
the layout with its access settings as JSON. For live GOL sources, shared
selections and versioned dashboards, open [Linked analytics](linked-analytics.md).

<div align="center">
    <img
        src="https://raw.githubusercontent.com/RealHinome/Galadril/refs/heads/gh-pages/images/dashboard-builder.gif"
        alt="Galadril Dashboard Builder Interface"
        width="600"
    />
</div>

## Key Components

The builder interface is divided into three primary functional areas:

### 1. Header & Identity

- **Dashboard Name** is available in **Dashboard settings**.
- **Action Bar**:
  - **Save Dashboard**: Downloads the layout and access configuration as
    a JSON file.
  - **Add a widget**: Opens the widget library to insert new data
    visualizations.

### 2. Access Control (RBAC)

The **Roles with access** section defines which user groups can view or
interact with the dashboard. You can configure this in two ways:

- **Manual Entry**: Type specific role names and press `Enter`.
- **Quick Select**: Use the preset tags to instantly assign standard permission
  levels.

### 3. Dashboard Canvas

Each widget toolbar contains **Edit** and **Delete**. On a wide screen, drag
the toolbar to move a widget or drag its bottom corner to resize it. On a narrow
screen, the widgets stack in their desktop reading order. You can still edit,
delete and export them. The export preserves the desktop positions and sizes.

## Widget Library

Use **Add a widget** to choose a preview. Alerts, objects and charts display an
empty state until data is available.

| Widget               | Best Used For                                                                           |
| :------------------- | :-------------------------------------------------------------------------------------- |
| **World Map**        | Visualizing geographic distribution of data points or edge device locations.            |
| **Indicator (Card)** | Displaying high-level, single-value metrics like `Total Inferences` or `System Uptime`. |
| **Line Chart**       | Tracking performance trends and latency over time.                                      |
| **Alerts List**      | Monitoring a real-time feed of system warnings or model threshold breaches.             |
| **Objects List**     | Reviewing granular data records or individual model detection results.                  |
