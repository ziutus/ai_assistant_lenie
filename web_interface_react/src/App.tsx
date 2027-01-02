import React from "react";
import Layout from "./modules/shared/components/Layout/Layout";
import Authorization from "./modules/shared/components/Authorization/authorization";
import { Navigate, Route, Routes, useLocation, useParams } from "react-router-dom";
import ContentGroupsPanel from "./modules/shared/components/ContentGroupsPanel/ContentGroupsPanel";
import Link from "./modules/shared/pages/link";
import Webpage from "./modules/shared/pages/webpage";
import Youtube from "./modules/shared/pages/youtube";
import Movie from "./modules/shared/pages/movie";
import Email from "./modules/shared/pages/email";
import SocialMediaPost from "./modules/shared/pages/socialMediaPost";
import Search from "./modules/shared/pages/search";
import List from "./modules/shared/pages/list";
import UploadFile from "./modules/shared/pages/file";
import Connect from "./modules/shared/pages/connect";
import Chunks from "./modules/shared/pages/chunks";
import NerChapters from "./modules/shared/pages/nerChapters";
import Spellcheck from "./modules/shared/pages/spellcheck";
import Formatting from "./modules/shared/pages/formatting";
import Chapters from "./modules/shared/pages/chapters";
import Places from "./modules/shared/pages/places";
import WorldEvents from "./modules/shared/pages/worldEvents";
import Geopolitics from "./modules/shared/pages/geopolitics";
import Products from "./modules/shared/pages/products";
import Concepts from "./modules/shared/pages/concepts";
import ProductDetail from "./modules/shared/pages/productDetail";
import Read from "./modules/shared/pages/read";
import Persons from "./modules/shared/pages/persons";
import PersonsReview from "./modules/shared/pages/personsReview";
import NerCorrections from "./modules/shared/pages/nerCorrections";
import NerGazetteer from "./modules/shared/pages/nerGazetteer";
import NerChannelGlossary from "./modules/shared/pages/nerChannelGlossary";
import Dictionaries from "./modules/shared/pages/dictionaries";
import NerDecisions from "./modules/shared/pages/nerDecisions";
import CompanyRegistry from "./modules/shared/pages/companyRegistry";
import Organizations from "./modules/shared/pages/organizations";
import ToolRecommendations from "./modules/shared/pages/toolRecommendations";
import Tools from "./modules/shared/pages/tools";
import Sources from "./modules/shared/pages/sources";
import YoutubeAdd from "./modules/shared/pages/youtubeAdd";
import Contacts from "./modules/shared/pages/contacts";
import Topics, { TopicDetail } from "./modules/shared/pages/topics";
import ContactDuplicates from "./modules/shared/pages/contactDuplicates";
import ContactMerge from "./modules/shared/pages/contactMerge";
import Contact from "./modules/shared/pages/contact";
import ContactCategories from "./modules/shared/pages/contactCategories";
import ProjectCards from "./modules/shared/pages/projectCards";
import ProjectCard from "./modules/shared/pages/projectCard";
import Recipes from "./modules/shared/pages/recipes";
import MealPlan from "./modules/shared/pages/mealPlan";
import ShoppingList from "./modules/shared/pages/shoppingList";
import ControlQuestions from "./modules/shared/pages/controlQuestions";
import Recipe from "./modules/shared/pages/recipe";
import ContactGroups from "./modules/shared/pages/contactGroups";
import ContactGroupDetail from "./modules/shared/pages/contactGroupDetail";
import ContactEventDetail from "./modules/shared/pages/contactEventDetail";
import ContactEvents from "./modules/shared/pages/contactEvents";
import ContactBirthdays from "./modules/shared/pages/contactBirthdays";
import InformationSources from "./modules/shared/pages/informationSources";
import LlmModels from "./modules/shared/pages/llmModels";
import LlmCosts from "./modules/shared/pages/llmCosts";
import GcpCosts from "./modules/shared/pages/gcpCosts";
import Costs from "./modules/shared/pages/costs";
import PrAnalyses from "./modules/shared/pages/prAnalyses";
import TextAnalyses from "./modules/shared/pages/textAnalyses";
import ServiceStatus from "./modules/shared/pages/serviceStatus";
import Stats from "./modules/shared/pages/stats";
import Feeds from "./modules/shared/pages/feeds";
import FeedReview from "./modules/shared/pages/feedReview";
import PromptTemplates from "./modules/shared/pages/promptTemplates";
import FeedReviewReasons from "./modules/shared/pages/feedReviewReasons";
import ContentGroups from "./modules/shared/pages/contentGroups";
import LlmAnalysis from "./modules/shared/pages/llmAnalysis";
import Jobs from "./modules/shared/pages/jobs";
import Scheduler from "./modules/shared/pages/scheduler";
import Entities from "./modules/shared/pages/entities";
import ChapterGroups from "./modules/shared/pages/chapterGroups";
import Chats from "./modules/shared/pages/chats";
import WhatsappGroups from "./modules/shared/pages/whatsappGroups";
import WhatsappGroup from "./modules/shared/pages/whatsappGroup";
import ChatConversation from "./modules/shared/pages/chatConversation";
import { AuthorizationContext } from "./modules/shared/context/authorizationContext";

const RequireAuth: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { apiKey } = React.useContext(AuthorizationContext);
  if (!apiKey) {
    return <Navigate to="/connect" replace />;
  }
  return <>{children}</>;
};

const DocumentEditorWithGroups: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { id } = useParams();
  return <>{id && <ContentGroupsPanel documentId={id} />}{children}</>;
};

function App() {
  const location = useLocation();
  const hideAuthorizationBar = location.pathname.startsWith("/read/");

  return (
    <Routes>
      <Route path="/connect" element={<Connect />} />
      <Route
        path="*"
        element={
          <RequireAuth>
            <Layout>
              <div className="App">
                {!hideAuthorizationBar && <Authorization />}
                <Routes>
                  <Route path="/" element={<Navigate to="/list" />} />
                  <Route path="/webpage/:id?" element={<DocumentEditorWithGroups><Webpage /></DocumentEditorWithGroups>} />
                  <Route path="/webpage/:id/content" element={<Webpage key="webpage-content" content />} />
                  <Route path="/text/:id?" element={<DocumentEditorWithGroups><Webpage key="text" documentType="text" /></DocumentEditorWithGroups>} />
                  <Route path="/text/:id/content" element={<Webpage key="text-content" content documentType="text" />} />
                  <Route path="/recipe/:id?" element={<DocumentEditorWithGroups><Webpage key="recipe" documentType="recipe" /></DocumentEditorWithGroups>} />
                  <Route path="/recipe/:id/content" element={<Webpage key="recipe-content" content documentType="recipe" />} />
                  <Route path="/link/:id?" element={<DocumentEditorWithGroups><Link /></DocumentEditorWithGroups>} />
                  <Route path="/movie/:id?" element={<DocumentEditorWithGroups><Movie /></DocumentEditorWithGroups>} />
                  <Route path="/movie/:id/content" element={<Movie key="movie-content" content />} />
                  <Route path="/youtube" element={<YoutubeAdd />} />
                  <Route path="/youtube/:id" element={<DocumentEditorWithGroups><Youtube /></DocumentEditorWithGroups>} />
                  <Route path="/youtube/:id/content" element={<Youtube key="youtube-content" content />} />
                  <Route path="/email/:id?" element={<DocumentEditorWithGroups><Email /></DocumentEditorWithGroups>} />
                  <Route path="/email/:id/content" element={<Email key="email-content" content />} />
                  <Route path="/social_media_post/:id?" element={<DocumentEditorWithGroups><SocialMediaPost /></DocumentEditorWithGroups>} />
                  <Route path="/social_media_post/:id/content" element={<SocialMediaPost key="social_media_post-content" content />} />
                  <Route path="/ner/:id" element={<NerChapters />} />
                  <Route path="/ner/:id/:chapter" element={<NerChapters />} />
                  <Route path="/spellcheck/:id" element={<Spellcheck />} />
                  <Route path="/formatting/:id" element={<Formatting />} />
                  <Route path="/chapters/:id" element={<Chapters />} />
                  <Route path="/chunks/:id" element={<Chunks />} />
                  <Route path="/read/:id" element={<Read />} />
                  <Route path="/entities/:id" element={<Entities />} />
                  <Route path="/list" element={<List />} />
                  <Route path="/persons/:id?" element={<Persons />} />
                  <Route path="/persons-review" element={<PersonsReview />} />
                  <Route path="/ner-corrections" element={<NerCorrections />} />
                  <Route path="/ner-gazetteer" element={<NerGazetteer />} />
                  <Route path="/ner-glossary" element={<NerChannelGlossary />} />
                  <Route path="/dictionaries" element={<Dictionaries />} />
                  <Route path="/ner-decisions" element={<NerDecisions />} />
                  <Route path="/company-registry" element={<CompanyRegistry />} />
                  <Route path="/organizations/:id?" element={<Organizations />} />
                  <Route path="/places" element={<Places />} />
                  <Route path="/world-events" element={<WorldEvents />} />
                  <Route path="/geopolitics" element={<Geopolitics />} />
                  <Route path="/concepts" element={<Concepts />} />
                  <Route path="/products" element={<Products />} />
                  <Route path="/products/:name" element={<ProductDetail />} />
                  <Route path="/sources" element={<Sources />} />
                  <Route path="/contacts" element={<Contacts />} />
                  <Route path="/topics" element={<Topics />} />
                  <Route path="/topics/:id" element={<TopicDetail />} />
                  <Route path="/contacts/duplicates" element={<ContactDuplicates />} />
                  <Route path="/contacts/merge" element={<ContactMerge />} />
                  <Route path="/contact-events" element={<ContactEvents />} />
                  <Route path="/contact-events/:id" element={<ContactEventDetail />} />
                  <Route path="/contact-birthdays" element={<ContactBirthdays />} />
                  <Route path="/contacts/:id" element={<Contact />} />
                  <Route path="/contact-categories" element={<ContactCategories />} />
                  <Route path="/project-cards" element={<ProjectCards />} />
                  <Route path="/project-cards/:id" element={<ProjectCard />} />
                  <Route path="/recipes" element={<Recipes />} />
                  <Route path="/meal-plan" element={<MealPlan />} />
                  <Route path="/meal-plan/shopping" element={<ShoppingList />} />
                  <Route path="/control-questions" element={<ControlQuestions />} />
                  <Route path="/recipes/:id" element={<Recipe />} />
                  <Route path="/contact-groups" element={<ContactGroups />} />
                  <Route path="/contact_groups/:id" element={<ContactGroupDetail />} />
                  <Route path="/information-sources" element={<InformationSources />} />
                  <Route path="/llm-models" element={<LlmModels />} />
                  <Route path="/llm-costs" element={<LlmCosts />} />
                  <Route path="/costs" element={<Costs />} />
                  <Route path="/cloud-costs/gcp" element={<GcpCosts />} />
                  <Route path="/pr-analyses" element={<PrAnalyses />} />
                  <Route path="/text-analyses" element={<TextAnalyses />} />
                  <Route path="/service-status" element={<ServiceStatus />} />
                  <Route path="/stats" element={<Stats />} />
                  <Route path="/feeds" element={<Feeds />} />
                  <Route path="/feed-review" element={<FeedReview />} />
                  <Route path="/prompt-templates" element={<PromptTemplates />} />
                  <Route path="/content-groups" element={<ContentGroups />} />
                  <Route path="/feed-review-reasons" element={<FeedReviewReasons />} />
                  <Route path="/tool-candidates-review" element={<Navigate to="/tool-recommendations?origin=ai_detected" replace />} />
                  <Route path="/tool-recommendations" element={<ToolRecommendations />} />
                  <Route path="/tools" element={<Tools />} />
                  <Route path="/llm-analysis" element={<LlmAnalysis />} />
                  <Route path="/jobs" element={<Jobs />} />
                  <Route path="/scheduler" element={<Scheduler />} />
                  <Route path="/chapter-groups" element={<ChapterGroups />} />
                  <Route path="/chats" element={<Chats />} />
                  <Route path="/whatsapp-groups" element={<WhatsappGroups />} />
                  <Route path="/whatsapp-groups/:id" element={<WhatsappGroup />} />
                  <Route path="/chats/:id" element={<ChatConversation />} />
                  <Route path="/search" element={<Search />} />
                  <Route path="/upload-file" element={<UploadFile />} />
                  <Route path="*" element={<p>404</p>} />
                </Routes>
              </div>
            </Layout>
          </RequireAuth>
        }
      />
    </Routes>
  );
}

export default App;
