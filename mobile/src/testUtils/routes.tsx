import TabsLayout from '../app/(tabs)/_layout';
import AppointmentDetailScreen from '../app/(tabs)/appointments/[id]';
import * as appointmentsLayout from '../app/(tabs)/appointments/_layout';
import AppointmentsScreen from '../app/(tabs)/appointments/index';
import RescheduleScreen from '../app/(tabs)/appointments/reschedule/[id]';
import * as bookLayout from '../app/(tabs)/book/_layout';
import ConfirmScreen from '../app/(tabs)/book/confirm';
import DoctorScreen from '../app/(tabs)/book/doctor/[id]';
import DoctorsScreen from '../app/(tabs)/book/doctors';
import DepartmentsScreen from '../app/(tabs)/book/index';
import SuccessScreen from '../app/(tabs)/book/success';
import ChatScreen from '../app/(tabs)/chat';
import * as helpLayout from '../app/(tabs)/help/_layout';
import RequestCallbackScreen from '../app/(tabs)/help/callback';
import HelpScreen from '../app/(tabs)/help/index';
import HomeScreen from '../app/(tabs)/index';
import * as profileLayout from '../app/(tabs)/profile/_layout';
import AddMemberScreen from '../app/(tabs)/profile/add';
import EditMemberScreen from '../app/(tabs)/profile/edit/[id]';
import ProfileScreen from '../app/(tabs)/profile/index';
import RootLayout from '../app/_layout';
import PhoneScreen from '../app/login';
import OtpScreen from '../app/otp';
import RegisterScreen from '../app/register';

/** Every route of the app, for renderRouter in tests. Layouts with settings are whole modules. */
export const routes = {
  _layout: RootLayout,
  login: PhoneScreen,
  otp: OtpScreen,
  register: RegisterScreen,
  '(tabs)/_layout': TabsLayout,
  '(tabs)/index': HomeScreen,
  '(tabs)/appointments/_layout': appointmentsLayout,
  '(tabs)/appointments/index': AppointmentsScreen,
  '(tabs)/appointments/[id]': AppointmentDetailScreen,
  '(tabs)/appointments/reschedule/[id]': RescheduleScreen,
  '(tabs)/book/_layout': bookLayout,
  '(tabs)/book/index': DepartmentsScreen,
  '(tabs)/book/doctors': DoctorsScreen,
  '(tabs)/book/doctor/[id]': DoctorScreen,
  '(tabs)/book/confirm': ConfirmScreen,
  '(tabs)/book/success': SuccessScreen,
  '(tabs)/chat': ChatScreen,
  '(tabs)/help/_layout': helpLayout,
  '(tabs)/help/index': HelpScreen,
  '(tabs)/help/callback': RequestCallbackScreen,
  '(tabs)/profile/_layout': profileLayout,
  '(tabs)/profile/index': ProfileScreen,
  '(tabs)/profile/add': AddMemberScreen,
  '(tabs)/profile/edit/[id]': EditMemberScreen,
};
