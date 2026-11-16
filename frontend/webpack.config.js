// Bundles src/lib/index.ts for Dash, following Plotly's
// dash-component-boilerplate. Dash serves React and ReactDOM itself, so they
// stay external, and JSX goes through a shim over them. The bundle goes to
// the staging package directory; see scripts/build-py.mjs.
const path = require("path");

module.exports = (env, argv) => ({
  entry: { main: "./src/lib/index.ts" },
  output: {
    path: path.resolve(__dirname, "janett_ui"),
    filename: "janett_ui.min.js",
    library: { name: "janett_ui", type: "window" },
    clean: true,
  },
  devtool: argv.mode === "production" ? "source-map" : "eval-source-map",
  externals: {
    react: "React",
    "react-dom": "ReactDOM",
  },
  resolve: {
    extensions: [".ts", ".tsx", ".js", ".jsx", ".mjs"],
    alias: {
      "@": path.resolve(__dirname, "src"),
      // Use Dash's React for JSX too; see src/lib/jsx-runtime.ts.
      "react/jsx-runtime$": path.resolve(__dirname, "src/lib/jsx-runtime.ts"),
    },
  },
  module: {
    rules: [
      {
        test: /\.tsx?$/,
        exclude: /node_modules/,
        use: { loader: "ts-loader", options: { transpileOnly: false } },
      },
    ],
  },
  performance: { hints: false },
});
