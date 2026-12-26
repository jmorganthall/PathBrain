"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const C = require("../lib/connect.js");

test("the link gives PathBrain's address and its test sites", () => {
  assert.deepEqual(C.target("#server=http%3A%2F%2F192.168.2.6%3A8000&sites=example.com,example.com,https%3A%2F%2Fwww.example.org%2Fx,%3Cb%3E"),
    { server: "http://192.168.2.6:8000", sites: ["example.com", "www.example.org"] });
  assert.deepEqual(C.target(""), { server: null, sites: [] });
});

test("only an address at home is taken from a link", () => {
  for (const h of ["localhost", "127.0.0.1", "10.0.0.5", "172.20.1.1", "192.168.2.6", "100.100.1.1", "nas", "tower-2", "nas.local", "pathbrain.home.arpa", "[fd12:3456::1]"]) assert.ok(C.atHome(h), h);
  for (const h of ["evil.example", "8.8.8.8", "172.32.0.1", "192.169.1.1", "100.128.0.1", "192.168.2.6.evil.example", "[2001:db8::1]"]) assert.ok(!C.atHome(h), h);
  assert.equal(C.target("#server=http://evil.example").server, null);
  assert.equal(C.target("#server=http://134744072").server, null, "a number is an address too");
});

test("the first name is a plain one", () => {
  assert.deepEqual(["macOS", "Windows", "Win32", "Linux", ""].map(C.guessName), ["Mac", "Windows PC", "Windows PC", "Linux PC", "My PC"]);
});
