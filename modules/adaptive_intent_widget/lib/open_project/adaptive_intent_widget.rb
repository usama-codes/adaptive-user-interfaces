# frozen_string_literal: true

#-- copyright
# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.
#++

module OpenProject
  module AdaptiveIntentWidget
    require "open_project/adaptive_intent_widget/engine"
    require "open_project/adaptive_intent_widget/user_assertion"

    STUDY_CONDITIONS = %w[baseline assistant].freeze

    # The user study build (docs/evaluation/user-study.md): "baseline" is plain
    # OpenProject with only the study recorder, "assistant" adds the recorder to
    # the widget. Any other value is a normal build.
    def self.study_condition(value = ENV.fetch("ADAPTIVE_UI_STUDY", nil))
      value.presence_in(STUDY_CONDITIONS)
    end

    # The baseline study build is plain OpenProject: no widget and no Assistant page.
    def self.assistant_shown?
      study_condition != "baseline"
    end

    # Administration > Plugins > Adaptive intent widget. Off renders
    # data-implicit-signals="off", so the widget records nothing for anyone.
    def self.implicit_signals_enabled?
      settings = (Setting.plugin_openproject_adaptive_intent_widget || {}).with_indifferent_access
      ActiveModel::Type::Boolean.new.cast(settings.fetch(:implicit_signals, true))
    end
  end
end
