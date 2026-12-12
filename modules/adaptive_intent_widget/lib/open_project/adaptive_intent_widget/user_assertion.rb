# frozen_string_literal: true

#-- copyright
# Adaptive UI for OpenProject
# Copyright (C) 2026 the Adaptive UI Team
#
# This program is free software; you can redistribute it and/or modify it under
# the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.
#++

require "openssl"

module OpenProject::AdaptiveIntentWidget
  # Signs the logged-in user's id so the adaptive UI service can trust which user
  # the widget speaks for. Verified by adaptive_ui_service/app/core/user_assertion.py
  # with the same ADAPTIVE_UI_SHARED_SECRET.
  module UserAssertion
    TTL = 12.hours

    module_function

    def for(user, secret: ENV.fetch("ADAPTIVE_UI_SHARED_SECRET", nil), now: Time.current)
      return if secret.blank? || user.nil? || !user.logged?

      payload = "#{user.id}.#{(now + TTL).to_i}"
      "#{payload}.#{OpenSSL::HMAC.hexdigest('SHA256', secret, payload)}"
    end
  end
end
