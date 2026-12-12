# frozen_string_literal: true

#-- copyright
# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.
#++

require "spec_helper"

RSpec.describe "hooks/adaptive_intent_widget/_widget" do
  subject(:widget_root) do
    render partial: "hooks/adaptive_intent_widget/widget", locals: { project: nil }
    Nokogiri::HTML.fragment(rendered).at_css("#adaptive-intent-widget-root")
  end

  context "with the default settings" do
    it "lets the widget suggest changes" do
      expect(widget_root["data-implicit-signals"]).to be_nil
    end
  end

  context "when an administrator turned suggestions off",
          with_settings: { plugin_openproject_adaptive_intent_widget: { "implicit_signals" => "0" } } do
    it "turns them off in the widget for every user" do
      expect(widget_root["data-implicit-signals"]).to eq("off")
    end
  end

  context "when an administrator turned suggestions back on",
          with_settings: { plugin_openproject_adaptive_intent_widget: { "implicit_signals" => "1" } } do
    it "lets the widget suggest changes" do
      expect(widget_root["data-implicit-signals"]).to be_nil
    end
  end
end
