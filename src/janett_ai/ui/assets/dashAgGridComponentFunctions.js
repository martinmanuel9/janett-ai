// Cell renderers for Dash AG Grid. Dash loads every script in this folder, and Dash AG Grid looks up a column's
// `cellRenderer` name in `window.dashAgGridComponentFunctions`.
var dagcomponentfuncs = (window.dashAgGridComponentFunctions = window.dashAgGridComponentFunctions || {});

// A packet number that opens the packet inspector. It keeps the click from selecting the row, so inspecting a
// packet never adds it to a flag, and writes `{index, timestamp}` into the page's pick store (`pickId`). The listener
// is native, on the button itself, because AG Grid handles row clicks with native listeners on the row's ancestors,
// which a React handler would reach only after them. It doesn't use the grid's `cellRendererData`: Dash AG Grid 35.3
// passes that prop on to AG Grid, which logs a warning for each click.
dagcomponentfuncs.PacketLink = function (props) {
  var ref = React.useRef(null);
  var pickId = props.pickId;
  var value = props.value;
  React.useEffect(
    function () {
      var button = ref.current;
      if (!button) {
        return undefined;
      }
      function inspect(event) {
        event.stopPropagation();
        window.dash_clientside.set_props(pickId, { data: { index: value, timestamp: Date.now() } });
      }
      function hold(event) {
        event.stopPropagation();
      }
      button.addEventListener("click", inspect);
      button.addEventListener("dblclick", hold);
      return function () {
        button.removeEventListener("click", inspect);
        button.removeEventListener("dblclick", hold);
      };
    },
    [pickId, value]
  );
  return React.createElement(
    "button",
    {
      ref: ref,
      type: "button",
      className: props.className,
      title: "Inspect packet " + value,
      "aria-label": "Inspect packet " + value,
    },
    String(value)
  );
};
