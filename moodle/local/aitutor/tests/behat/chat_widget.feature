@local @local_aitutor
Feature: Tutor chat is available on a Book for an enrolled student

  Background:
    Given the following "courses" exist:
      | fullname     | shortname |
      | Tutor course | TUTOR     |
    And the following "users" exist:
      | username | firstname | lastname |
      | learner  | Tutor     | Learner  |
    And the following "course enrolments" exist:
      | user    | course | role    |
      | learner | TUTOR  | student |
    And the following "activity" exists:
      | course   | TUTOR      |
      | activity | book       |
      | name     | Tutor book |
    And the following "mod_book > chapters" exist:
      | book       | title          | content          |
      | Tutor book | First chapter  | A practice page  |
      | Tutor book | Second chapter | A worked example |
    And I log in as "admin"
    And I navigate to "Plugins > Local plugins > AI Tutor" in site administration
    And I set the field "Enable AI Tutor" to "1"
    And I set the field "Agent service URL" to "http://localhost:8765"
    And I set the field "JWT shared secret" to "behat-only-secret"
    And I press "Save changes"
    And I log out
    And I log in as "learner"
    And I am on the "Tutor book" "book activity" page

  @javascript
  Scenario: Open and close the Tutor widget while reading different Book chapters
    When I press "AI Tutor"
    Then I should see "A practice page" in the ".book_content" "css_element"
    And I should see "Send" in the "#local-aitutor-panel" "css_element"
    And I should see "Explain this part in more detail" in the "#local-aitutor-panel" "css_element"
    When I follow "Next: Second chapter"
    And I press "AI Tutor"
    Then I should see "A worked example" in the ".book_content" "css_element"
    And I should see "Explain this part in more detail" in the "#local-aitutor-panel" "css_element"
    When I click on "#local-aitutor-panel [data-action=close]" "css_element"
    Then I should see "AI Tutor" in the "#local-aitutor-chat" "css_element"

  @javascript
  Scenario: Rate only a completed Tutor reply that has a trace
    Given Tutor chat and feedback use a simulated agent
    When I press "AI Tutor"
    And I set the field "message" to "First question"
    And I press "Send"
    Then I should see "Reply without a trace" in the "#local-aitutor-panel" "css_element"
    And ".local-aitutor-feedback" "css_element" should not exist
    When I set the field "message" to "Second question"
    And I press "Send"
    Then I should see "Fallback reply" in the "#local-aitutor-panel" "css_element"
    And ".local-aitutor-feedback" "css_element" should not exist
    When I set the field "message" to "Third question"
    And I press "Send"
    Then ".local-aitutor-feedback [aria-label='This answer was helpful'][aria-pressed='false']" "css_element" should exist
    When I click on ".local-aitutor-feedback [aria-label='This answer was helpful']" "css_element"
    Then I should see "Thank you for your feedback" in the ".local-aitutor-feedback" "css_element"
    And ".local-aitutor-feedback [aria-label='This answer was helpful'][aria-pressed='true']" "css_element" should exist
    When I click on ".local-aitutor-feedback [aria-label='This answer was not helpful']" "css_element"
    Then ".local-aitutor-feedback textarea[maxlength='500']" "css_element" should exist
    When I set the field "feedback_comment" to "Please give an example"
    And I click on ".local-aitutor-feedback button[type=submit]" "css_element"
    Then I should see "Could not send feedback. Try again." in the ".local-aitutor-feedback" "css_element"
    When I click on ".local-aitutor-feedback button[type=submit]" "css_element"
    Then ".local-aitutor-feedback [aria-label='This answer was not helpful'][aria-pressed='true']" "css_element" should exist
    And Tutor ratings were posted for the traced reply with fresh tokens
