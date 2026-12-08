@local @local_aitutor
Feature: Tutor chat is available on a Book for an enrolled student

  @javascript
  Scenario: Open and close the Tutor widget from a Book chapter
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
    And I log in as "admin"
    And I navigate to "Plugins > Local plugins > AI Tutor" in site administration
    And I set the field "Enable AI Tutor" to "1"
    And I set the field "Agent service URL" to "http://localhost:8765"
    And I press "Save changes"
    And I am on the "Tutor book" "book activity" page
    And I set the following fields to these values:
      | Chapter title | First chapter   |
      | Content       | A practice page |
    And I press "Save changes"
    And I log out
    When I log in as "learner"
    And I am on the "Tutor book" "book activity" page
    And I press "AI Tutor"
    Then I should see "Send" in the "#local-aitutor-panel" "css_element"
    When I click on "#local-aitutor-panel [data-action=close]" "css_element"
    Then I should see "AI Tutor" in the "#local-aitutor-chat" "css_element"
