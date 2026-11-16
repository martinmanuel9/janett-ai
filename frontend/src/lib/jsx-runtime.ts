// The automatic JSX runtime, built on the React that Dash serves.
//
// Webpack aliases `react/jsx-runtime` here, for our code and for packages
// such as motion. Bundling React's own runtime would pin it to the
// production build and mismatch Dash's development React in debug mode.
import React from "react";

type Props = { children?: React.ReactNode; [prop: string]: unknown };

function create(type: React.ElementType, props: Props, key: React.Key | undefined, isStatic: boolean) {
  const { children, ...rest } = props;
  const config: Record<string, unknown> = key === undefined ? rest : { ...rest, key };
  if (children === undefined) {
    return React.createElement(type, config);
  }
  // `jsxs` passes a fixed list of children, which need no keys; spread them
  // as separate arguments the way classic JSX does.
  if (isStatic && Array.isArray(children)) {
    return React.createElement(type, config, ...children);
  }
  return React.createElement(type, config, children);
}

export const Fragment = React.Fragment;

export function jsx(type: React.ElementType, props: Props, key?: React.Key) {
  return create(type, props, key, false);
}

export function jsxs(type: React.ElementType, props: Props, key?: React.Key) {
  return create(type, props, key, true);
}
