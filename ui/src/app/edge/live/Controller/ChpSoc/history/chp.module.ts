import { CommonModule } from "@angular/common";
import { NgModule } from "@angular/core";
import { SharedModule } from "src/app/shared/shared.module";
import { ControllerChpChartComponent } from "./chart/chart";
import { FlatComponent } from "./flat/flat";
import { ControllerChpHistoryComponent } from "./new-navigation/new-navigation";
import { ControllerChpOverviewComponent } from "./overview/overview";

@NgModule({
    imports: [
        CommonModule,
        SharedModule,
        ControllerChpHistoryComponent,
        ControllerChpChartComponent,
        FlatComponent,
        ControllerChpOverviewComponent,
    ],
    exports: [
        FlatComponent,
        ControllerChpChartComponent,
        ControllerChpOverviewComponent,
        ControllerChpHistoryComponent,
    ],
})
export class ControllerChpHistory {}
